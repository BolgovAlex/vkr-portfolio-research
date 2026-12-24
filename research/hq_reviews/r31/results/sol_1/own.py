"""Прием собственного счета и проверенного результата для одного слота R31"""

import csv
from fractions import Fraction
import json

from .arithmetic import restrict
from .sources import (
    ISSUE, SEMANTIC_CASES, SLOT_KEY, Inputs, Refusal, digest, encode, hash_field, require, verify,
)


TEST = "TEST_ONLY"
DENIED = "NOT_GRANTED"
ORIGIN_FIELDS = {"scope", "authorization", "attempt_sha256", "decision_sha256", "previous", "begin", "end"}
BEGIN_FIELDS = {"event", "slot", "mode", "inputs", "previous_sha256", "remaining"}
END_FIELDS = {"event", "begin_sha256", "status", "reason", "exit_code", "cases", "evidence_sha256", "targets_sha256"}
ZERO_BUDGET = dict(decisions=0, kelly=0, markowitz=0)


def _document(raw, fields, key, name):
    doc = json.loads(raw)
    require(type(doc) is dict and doc.keys() == fields and encode(doc) == raw,
            key, f"неверный канонический документ {name}")
    return doc


def _check_origin(origin, slot, previous, bound, stamp, decision_sha256, key, test_only):
    required_scope = TEST if test_only else "OWN"
    require(origin["scope"] == required_scope, key, "происхождение другого режима")
    require(origin["authorization"] in ("GRANTED", DENIED), key, "неизвестный статус допуска")
    require(origin["decision_sha256"] == decision_sha256, key, "происхождение другого решения")
    hash_field(origin["attempt_sha256"], key, "попытки")
    if test_only:
        require(origin["authorization"] == slot["authorization"] == DENIED, key, "TEST_ONLY требует NOT_GRANTED")

    begin, end = origin["begin"], origin["end"]
    require(type(begin) is dict and begin.keys() == BEGIN_FIELDS and begin["event"] == "BEGIN"
            and begin["mode"] == "OWN" and begin["slot"] == slot, key, "BEGIN другого слота или режима")
    prior = origin["previous"]
    if previous is None:
        require(prior is None and begin["previous_sha256"] is None, key, "у первого слота нет предыдущего END")
    else:
        require(type(prior) is dict and prior.keys() == {*previous, "end_sha256"}
                and all(previous[f] == prior[f] for f in previous), key, "происхождение другого предыдущего снимка")
        hash_field(prior["end_sha256"], key, "предыдущего END")
        require(begin["previous_sha256"] == prior["end_sha256"], key, "BEGIN привязан к другому END")

    packet = bound.packet
    lock = json.loads(packet.lock)
    described = dict(
        ledger_sha256=stamp["ledger_sha256"], bound_sha256=stamp["bound_sha256"],
        packet_lock_sha256=stamp["packet_lock_sha256"],
        hashes={name: digest(raw) for name, raw in packet.files.items()},
        matrices={kind: ref["matrix_sha256"] for kind, ref in lock["matrices"].items()},
    )
    require(begin["inputs"] == described, key, "BEGIN привязан к другому счету или матрицам")
    if test_only:
        require(encode(begin["remaining"]) == encode(ZERO_BUDGET), key, "бюджет TEST_ONLY должен быть нулевым")

    require(end is not None, key, "нет завершенного END", "UNKNOWN")
    require(type(end) is dict and end.keys() == END_FIELDS and end["event"] == "END"
            and end["begin_sha256"] == digest(encode(begin)), key, "END другого BEGIN")
    status = end["status"]
    require(status in ("PASS", "STOP", "UNKNOWN") and type(end["reason"]) is str, key, "неверный статус END")
    require(status == "PASS", key, end["reason"] or "решение остановлено в END", str(status))
    require(type(end["exit_code"]) is int and end["exit_code"] == 0 and not end["reason"]
            and end["cases"] == SEMANTIC_CASES, key, "нет четырех завершенных представлений")
    hash_field(end["evidence_sha256"], key, "результата проверяющего")
    require(end["targets_sha256"] == stamp["targets_sha256"], key, "END не подтверждает эти цели")


def _diagnostics(inputs, account, targets, slot):
    key = slot["model"], slot["signal"]
    instruments = {r["security_id"]: (r["held_shares"], r["mark_usd"]) for r in account.holdings}
    active = {r["security_id"] for r in account.marks if r["active"] == "1"}
    goals = {}
    for row in inputs.r29.rows(targets, inputs.r29.TARGETS):
        sid, status, qty = (row[name] for name in ("security_id", "rule_status", "target_shares"))
        issue = *key, sid
        require(tuple(row[f] for f in ISSUE[:2]) == key and sid in instruments and sid not in goals,
                issue, "чужой или повторный ключ цели")
        require(status != "UNKNOWN" and qty != "", issue, "целое количество не доказано", "UNKNOWN")
        require(sid in active or Fraction(qty) == 0, issue, "доказанная цель не обнуляет остаток к выходу")
        goals[sid] = status, qty
    require(goals.keys() == instruments.keys(), key, "цели не покрывают полный состав", "UNKNOWN")
    rows, cash = restrict(inputs.r20, key, instruments, goals, account.state["settled_usd"])
    context = dict(scope=TEST, authorization=DENIED, **{name: slot[name] for name in SLOT_KEY})
    return dict(rows=[dict(context, **row) for row in rows], cash={name: str(amount) for name, amount in cash.items()})


def build(root, slot, account, inventory, inventory_sha256, targets, decision, decision_sha256, *,
          previous, origin=None, origin_sha256=None, test_only=False):
    """В R31 OWN возвращает только TEST_ONLY-диагностику, REPLAY передается R30"""
    key = ()
    last_date = ""
    try:
        key = tuple(slot.get(field, "") for field in SLOT_KEY)
        require(type(test_only) is bool, key, "неверный флаг TEST_ONLY")
        verify(decision, decision_sha256, key, "документа решения")
        verify(inventory, inventory_sha256, key, "описи учета")
        inputs = Inputs(root)
        stamp = _document(decision, inputs.r30.DECISION_FIELDS, key, "решения")
        if stamp["mode"] == "REPLAY":
            require(origin is None and origin_sha256 is None and not test_only, key, "OWN-вход в REPLAY")
            return inputs.r30.build(root, slot, account, inventory, inventory_sha256, targets,
                                    decision, decision_sha256, previous=previous)

        require(stamp["mode"] == "OWN", key, "неизвестный режим решения")
        require(type(slot) is dict and slot == inputs.schedule.get(slot.get("slot")), key,
                "слот отличается от закрепленного расписания")
        last_date = inputs.r30._previous(inputs.schedule, slot, previous, inventory_sha256, key)
        require(stamp["slot"] == slot, key, "документ решения принадлежит другому слоту или проходу")
        for field in inputs.r30.DECISION_HASHES:
            hash_field(stamp[field], key, field)
        require(stamp["ledger_sha256"] == inventory_sha256, key, "ledger_sha256 не совпадает с описью учета")
        verify(origin, origin_sha256, key, "происхождения решения")
        receipt = _document(origin, ORIGIN_FIELDS, key, "происхождения")
        verify(targets, stamp["targets_sha256"], key, "целей решения")

        bound = inputs.bind_own(account, inventory, inventory_sha256)
        packet = bound.packet
        lock = json.loads(packet.lock)
        require(bound.inventory_sha256 == stamp["bound_sha256"] and bound.inventory == inventory, key,
                "bound_sha256 не совпадает с привязанной описью")
        require(digest(packet.lock) == stamp["packet_lock_sha256"], key, "packet_lock_sha256 отличается")
        require((packet.model, packet.signal, lock["execution"]) == (slot["model"], slot["signal"], slot["execution"])
                and digest(packet.files["forecast.json"]) == lock["hashes"]["forecast.json"] == slot["forecast_sha256"],
                key, "сигнал, следующая сессия или прогноз не совпадают с расписанием")
        _check_origin(receipt, slot, previous, bound, stamp, decision_sha256, key, test_only)
        require(test_only, key, "NOT_GRANTED: выдача OWN в R31 закрыта")
        return dict(scope=TEST, authorization=DENIED, ledger_sha256=inventory_sha256,
                    bound_sha256=bound.inventory_sha256, packet_lock_sha256=digest(packet.lock),
                    decision_sha256=decision_sha256, origin_sha256=origin_sha256,
                    **_diagnostics(inputs, account, targets, slot))
    except Refusal as error:
        error.last_accepted_date = last_date
        raise
    except (ValueError, KeyError, TypeError, AttributeError, OSError, ArithmeticError, csv.Error, ImportError) as error:
        status = getattr(error, "status", "UNKNOWN" if isinstance(error, FileNotFoundError) else "STOP")
        raise Refusal(status, getattr(error, "key", key), getattr(error, "strerror", str(error)),
                      getattr(error, "last_accepted_date", last_date)) from None
