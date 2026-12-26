"""Проверка закрепленных целей и кассовой отсечки без выдачи заявок"""
import csv
from fractions import Fraction
import json

from research.hq_reviews.r20.results.sol_1 import run as rules
from research.hq_reviews.r26.results.sol_1 import decision
from research.hq_reviews.r26.results.sol_2.month_ledger import text
from research.hq_reviews.r29.results.sol_1.sources import TARGETS, digest, require, rows, verify


JAN, FEB = "2020-01-31", "2020-02-28"
SLOTS = {
    JAN: {"H": "4", "B": "5", "M": "6"},
    FEB: {"H": "7", "B": "8", "M": "9"},
}
AUTHORIZATION = "NOT_GRANTED"
ARCHIVE = "ARCHIVE_TEST_ONLY"
PREPARATION = "PREPARATION_ONLY"
FILES = {"state.csv", "holdings.csv", "marks.csv", "forecast.json"}
REPORT_KEY = {"model", "signal", "scope", "authorization", "status"}


def _verify_bound(slot, bound, lock_sha256):
    key = slot["model"], slot["signal"]
    packet = bound.packet
    verify(packet.lock, lock_sha256, key, "внешний SHA-256 lock")
    lock = json.loads(packet.lock)
    require(
        (packet.model, packet.signal) == key and (lock["model"], lock["signal"], lock["execution"])
        == (*key, slot["execution"]), key, "пакет другой книги, сигнала или сессии",
    )
    require(set(packet.files) == FILES, key, "неполный или лишний набор файлов решения")
    hashes = {name: digest(raw) for name, raw in packet.files.items()}
    require(hashes == lock["hashes"] and hashes["forecast.json"] == slot["forecast_sha256"],
            key, "файлы отличаются от описи решения")
    verify(bound.inventory, bound.inventory_sha256, key, "SHA-256 описи OWN")
    inventory = json.loads(bound.inventory)
    require(inventory.get("complete") is True and inventory == dict(
        model=key[0], signal=key[1], complete=True, hashes=hashes,
    ), key, "опись OWN отличается от пакета")
    require(packet.matrices.keys() == lock["matrices"].keys() == {"once", "separate"} and all(
        digest(raw) == lock["matrices"][mode]["file_sha256"] for mode, raw in packet.matrices.items()
    ), key, "матрицы отличаются от описи решения")
    return packet, lock["ids"]


def _buy_deltas(packet, active_ids, raw_targets):
    key = packet.model, packet.signal
    states = rows(packet.files["state.csv"], decision.STATE)
    require(len(states) == 1, key, "нужна одна строка счета")
    state, = states
    require((state["model"], state["signal"]) == key, key, "счет другой книги или даты")
    settled = decision.exact(state["settled_usd"], key, "settled_usd")
    require(settled >= 0, key, "отрицательная доступная касса")

    holdings = decision.issue_index(rows(packet.files["holdings.csv"], decision.HOLDINGS), *key, "остатки")
    marks = decision.issue_index(rows(packet.files["marks.csv"], decision.MARKS), *key, "отметки")
    require(holdings.keys() == marks.keys(), key, "неполное покрытие остатков и отметок", "UNKNOWN")
    require(
        all(mark["active"] in ("0", "1") for mark in marks.values())
        and [sid for sid, mark in marks.items() if mark["active"] == "1"] == active_ids,
        key, "состав активных выпусков отличается от описи",
    )
    targets = {}
    for row in rows(raw_targets, TARGETS):
        sid = row["security_id"]
        issue = *key, sid
        require(
            (row["model"], row["signal"]) == key and sid in holdings and sid not in targets,
            issue, "чужой, лишний или повторный ключ цели",
        )
        targets[sid] = row["rule_status"], row["target_shares"]
    require(targets.keys() == holdings.keys(), key, "цели не покрывают полный состав", "UNKNOWN")

    buys = []
    for sid, (status, qty) in targets.items():
        issue = *key, sid
        require(status != "UNKNOWN" and qty != "", issue, "целое количество не доказано", "UNKNOWN")
        goal = decision.exact(qty, issue, "target_shares")
        require(marks[sid]["active"] == "1" or goal == 0, issue, "ненулевая цель выбывшего выпуска")
        position = holdings[sid]
        mark = decision.exact(marks[sid]["mark_usd"], issue, "mark_usd")
        require(mark == decision.exact(position["mark_usd"], issue, "mark_usd в остатках"),
                issue, "отметки расходятся")
        order = rules.raw_order(issue, (position["held_shares"], str(mark)), (status, qty))
        if order.shares > 0:
            buys.append(order)
    return buys, settled


def _cash_interval(buys, settled):
    unit = {order.key[-1]: Fraction(order.limit_cents, 100) * rules.FEE_FACTOR for order in buys}
    raw = {order.key[-1]: order.shares for order in buys}
    reserve = sum((raw[sid] * price for sid, price in unit.items()), Fraction())
    if settled >= reserve:
        lower, upper = reserve, None
        lower_ids, upper_ids = tuple(raw), ()
        scaled_reserve = reserve
    else:
        sent = {sid: (amount * settled) // reserve for sid, amount in raw.items()}
        minima = {sid: reserve * sent[sid] / amount for sid, amount in raw.items()}
        maxima = {sid: reserve * (sent[sid] + 1) / amount for sid, amount in raw.items()}
        lower, upper = max(minima.values()), min(maxima.values())
        lower_ids = tuple(sid for sid, cash in minima.items() if cash == lower)
        upper_ids = tuple(sid for sid, cash in maxima.items() if cash == upper)
        scaled_reserve = sum((sent[sid] * price for sid, price in unit.items()), Fraction())
    return dict(
        settled_usd=text(settled), required_full_cash_usd=text(reserve),
        cash_limited_reserve_usd=text(scaled_reserve),
        lower_usd=text(lower), lower_inclusive=True, lower_security_ids=lower_ids,
        upper_usd=text(upper) if upper is not None else None,
        upper_inclusive=False if upper is not None else None, upper_security_ids=upper_ids,
        next_increase_usd=text(upper - settled) if upper is not None else None,
    )


def inspect(slot, bound, report, *, lock_sha256, targets_sha256):
    """Вернуть интервал архивной проверки или отказ без количеств и заявок"""
    slot = slot if isinstance(slot, dict) else {}
    context = dict(
        model=slot.get("model", ""), signal=slot.get("signal", ""), slot=slot.get("slot", ""),
        scope="", authorization=AUTHORIZATION, submission="STOP",
    )
    key = context["model"], context["signal"]
    step = "slot"
    try:
        model, signal = key
        expected = SLOTS.get(signal, {}).get(model)
        require(
            expected is not None and (slot.get("slot"), slot.get("path"), slot.get("authorization")) ==
            (expected, "nominal", AUTHORIZATION), key, "слот вне закрепленного участка",
        )
        scope = ARCHIVE if signal == JAN else PREPARATION
        context["scope"] = scope
        step = "inventory"
        packet, active = _verify_bound(slot, bound, lock_sha256)
        context["packet_lock_sha256"] = lock_sha256
        step = "report"
        require(
            isinstance(report, dict) and (report.get("model"), report.get("signal"), report.get("scope"),
                                          report.get("authorization")) == (*key, scope, AUTHORIZATION),
            key, "ответ другой книги, даты, области или допуска",
        )
        status = report.get("status")
        if status in ("STOP", "UNKNOWN"):
            require(
                report.keys() == REPORT_KEY | {"step", "reason"} and targets_sha256 is None
                and all(isinstance(report[field], str) and report[field].strip() for field in ("step", "reason")),
                key, "отказ требует шага, причины и отсутствия целей",
            )
            return dict(context, status=status, step=report["step"], reason=report["reason"])
        require(scope == ARCHIVE, key, "для 28.02 выдача целей закрыта")
        require(status == "PASS" and report.keys() == REPORT_KEY | {
            "packet_lock_sha256", "targets_sha256", "targets",
        }, key, "неверный формат архивного ответа")
        require(report["packet_lock_sha256"] == lock_sha256, key, "ответ привязан к другой описи")
        step = "targets"
        verify(report["targets"], targets_sha256, key, "внешний SHA-256 целей")
        require(report["targets_sha256"] == targets_sha256, key, "хеш целей в ответе отличается")
        buys, settled = _buy_deltas(packet, active, report["targets"])
        step = "cash"
        return dict(context, status="PASS", step=step, targets_sha256=targets_sha256,
                    **_cash_interval(buys, settled))
    except (ValueError, AttributeError, KeyError, TypeError, csv.Error, ArithmeticError) as error:
        issue = getattr(error, "key", ())
        return dict(context, status=getattr(error, "status", "STOP"), step=step, reason=str(error),
                    security_id=issue[2] if len(issue) == 3 else "")
