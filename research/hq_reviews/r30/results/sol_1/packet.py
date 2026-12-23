"""Проверить передачу счета и собрать подачу одной книги"""

import csv
from fractions import Fraction
import json

from .sources import Inputs, Refusal, SLOT_KEY, SOL1, digest, encode, hash_field, require, verify


DECISION_HASHES = ("ledger_sha256", "bound_sha256", "packet_lock_sha256", "targets_sha256")
DECISION_FIELDS = {"slot", "mode", *DECISION_HASHES}
PREVIOUS_FIELDS = {"slot", "snapshot_sha256", "inventory_sha256"}
SUBMISSION_FIELDS = {"slot", "decision_sha256", "orders_sha256", "packets_sha256",
                     "holdings_sha256", "packet_commitment", "holdings_commitment"}
HOLDINGS_FIELDS = ("model", "signal", "security_id", "held_shares")


def _previous(schedule, slot, previous, inventory_sha256, key):
    prior_slot = slot["previous_slot"]
    if not prior_slot:
        require(previous is None, key, "у первого слота нет предыдущего снимка")
        return ""
    require(previous is not None, key, "нет отдельно закрепленного предыдущего снимка", "UNKNOWN")
    require(type(previous) is dict and previous.keys() == PREVIOUS_FIELDS, key, "другая схема предыдущего снимка")
    prior = schedule[prior_slot]
    require(previous["slot"] == prior and (prior["path"], prior["model"], prior["end"]) ==
            (slot["path"], slot["model"], slot["signal"]), key, "предыдущий снимок из другого слота, книги или прохода")
    hash_field(previous["snapshot_sha256"], key, "предыдущего снимка")
    hash_field(previous["inventory_sha256"], key, "описи от предыдущего снимка")
    require(previous["inventory_sha256"] == inventory_sha256, key, "опись учета не принадлежит предыдущему снимку")
    return prior["end"]


def _holdings(account, table):
    ordered = sorted(account.holdings, key=lambda row: row["security_id"])
    positions = [{field: row[field] for field in HOLDINGS_FIELDS} for row in ordered]
    for row in positions:
        # После проверки в submit остаток заведомо целый и неотрицательный
        row["held_shares"] = str(int(Fraction(row["held_shares"])))
    return table(positions, HOLDINGS_FIELDS)


def build(root, slot, account, inventory, inventory_sha256, targets, decision, decision_sha256, *, previous):
    """Собрать подачу по отдельно закрепленному решению и доверенной передаче учета"""
    key = ()
    last_date = ""
    try:
        key = tuple(slot.get(field, "") for field in SLOT_KEY)
        verify(decision, decision_sha256, key, "документа решения")
        verify(inventory, inventory_sha256, key, "описи учета")
        stamp = json.loads(decision)
        require(type(stamp) is dict and stamp.keys() == DECISION_FIELDS and encode(stamp) == decision,
                key, "нужен канонический документ решения с точным набором полей")
        for field in DECISION_HASHES:
            hash_field(stamp[field], key, field)
        mode = stamp["mode"]
        require(mode in ("REPLAY", "OWN"), key, "неизвестный режим решения")

        inputs = Inputs(root)
        require(type(slot) is dict and slot == inputs.schedule.get(slot.get("slot")), key,
                "слот отличается от закрепленного расписания")
        last_date = _previous(inputs.schedule, slot, previous, inventory_sha256, key)
        require(stamp["slot"] == slot, key, "документ решения принадлежит другому слоту, книге или проходу")
        require(stamp["ledger_sha256"] == inventory_sha256, key, "ledger_sha256 не совпадает с описью учета")
        verify(targets, stamp["targets_sha256"], key, "целей решения")
        require(mode != "REPLAY" or slot["path"] == "nominal", key, "архивное решение доступно только в nominal")

        binder = inputs.module(f"{SOL1}/binding.py")
        bound = binder.bind_decision(inputs.root, account, inventory, inventory_sha256, mode=mode)
        packet = bound.packet
        lock = json.loads(packet.lock)
        require(bound.inventory_sha256 == stamp["bound_sha256"], key, "bound_sha256 не совпадает с привязанной описью")
        require(digest(packet.lock) == stamp["packet_lock_sha256"], key, "packet_lock_sha256 не совпадает с описанием пакета")
        require((packet.model, packet.signal, lock["execution"]) == (slot["model"], slot["signal"], slot["execution"])
                and digest(packet.files["forecast.json"]) == lock["hashes"]["forecast.json"] == slot["forecast_sha256"],
                key, "сигнал, следующая сессия или прогноз не совпадают с расписанием")
        require(mode == "REPLAY", key, "в R30 для OWN действует запрет подачи целей")

        submission = inputs.module(f"{SOL1}/submission.py")
        sent = submission.submit(inputs.root, slot, account, targets, stamp["targets_sha256"])
        holdings = _holdings(account, inputs.r29.table)
        held_sha = digest(holdings)
        orders_sha, packets_sha = sent["orders_sha256"], sent["packets_sha256"]
        path, model, signal, execution = (slot[field] for field in ("path", "model", "signal", "execution"))
        terra = inputs.terra_access()
        document = encode(dict(
            slot=slot, decision_sha256=decision_sha256, orders_sha256=orders_sha, packets_sha256=packets_sha,
            holdings_sha256=held_sha,
            packet_commitment=terra.packet_commitment(path, model, signal, execution, orders_sha, packets_sha),
            holdings_commitment=terra.holdings_commitment(path, model, signal, "1", held_sha),
        ))
        return dict(orders=sent["orders"], packets=sent["packets"], holdings=holdings,
                    submission=document, submission_sha256=digest(document))
    except Refusal as error:
        error.last_accepted_date = last_date
        raise
    except (ValueError, KeyError, TypeError, AttributeError, OSError, ArithmeticError, csv.Error, ImportError) as error:
        status = getattr(error, "status", "UNKNOWN" if isinstance(error, FileNotFoundError) else "STOP")
        raise Refusal(status, getattr(error, "key", key), getattr(error, "strerror", str(error)), last_date) from None
