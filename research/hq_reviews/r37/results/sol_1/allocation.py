"""Прием отчета Astra и точная кассовая диагностика R36"""
import csv
from fractions import Fraction
from itertools import combinations

from research.hq_reviews.r20.results.sol_1 import run as rules
from research.hq_reviews.r26.results.sol_1 import decision
from research.hq_reviews.r26.results.sol_2.month_ledger import text
from research.hq_reviews.r29.results.sol_1.sources import TARGETS, require, rows, verify
from research.hq_reviews.r35.results.sol_1 import feasibility


def _orders(packet, active_ids, raw_targets):
    key = packet.model, packet.signal
    states = rows(packet.files["state.csv"], decision.STATE)
    require(len(states) == 1, key, "нужна одна строка счета")
    state, = states
    require((state["model"], state["signal"]) == key, key, "счет другой книги или даты")
    cash = decision.exact(state["settled_usd"], key, "settled_usd")
    require(cash >= 0, key, "отрицательная доступная касса")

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
    # R22 выводит у M все ключи по алфавиту, у H и B сначала порядок матрицы
    expected = sorted(holdings) if packet.model == "M" else list(active_ids) + sorted(holdings.keys() - set(active_ids))
    require(list(targets) == expected, key, "порядок целей отличается от порядка доказательств")

    orders = []
    for sid, (status, qty) in targets.items():
        issue = *key, sid
        require(status != "UNKNOWN" and qty != "", issue, "целое количество не доказано", "UNKNOWN")
        goal = decision.exact(qty, issue, "target_shares")
        active = marks[sid]["active"] == "1"
        require(active or goal == 0, issue, "ненулевая цель выбывшего выпуска")
        position = holdings[sid]
        mark = decision.exact(marks[sid]["mark_usd"], issue, "mark_usd")
        require(mark == decision.exact(position["mark_usd"], issue, "mark_usd в остатках"),
                issue, "отметки расходятся")
        order = rules.raw_order(issue, (position["held_shares"], str(mark)), (status, qty))
        orders.append((order, status, active))
    return cash, orders


def addition_bounds(units, budget):
    """Проверить бюджет, выбирая не более одной недостающей акции каждого выпуска"""
    by_cost = sorted(units, key=lambda sid: (units[sid], sid))
    all_units = sum(units.values(), Fraction())
    cheapest_cost = Fraction()
    cheapest = []
    next_cost = None
    for sid in by_cost:
        cost = cheapest_cost + units[sid]
        if cost > budget:
            next_cost = cost
            break
        cheapest.append(sid)
        cheapest_cost = cost

    size = len(cheapest)
    dearest, dearest_cost = tuple(sorted(cheapest)), cheapest_cost
    for group in combinations(sorted(units), size):
        cost = sum((units[sid] for sid in group), Fraction())
        if dearest_cost < cost <= budget:
            dearest, dearest_cost = group, cost

    return dict(
        eligible=len(units), max_additions=size, budget_usd=text(budget), all_units_usd=text(all_units),
        cheapest_usd=text(cheapest_cost), cheapest_ids=tuple(sorted(cheapest)),
        dearest_usd=text(dearest_cost), dearest_ids=dearest,
        next_size_min_usd=text(next_cost) if next_cost is not None else None,
    )


def calculate(packet, active_ids, raw_targets) -> dict:
    """Разложение R36 по переданному состоянию и целям в исходном порядке"""
    cash, orders = _orders(packet, active_ids, raw_targets)
    units = {
        order.key[-1]: Fraction(order.limit_cents, 100) * rules.FEE_FACTOR
        for order, _, _ in orders if order.shares > 0
    }
    full = sum((order.shares * units[order.key[-1]] for order, _, _ in orders if order.shares > 0), Fraction())
    scale = min(Fraction(1), cash / full) if full else Fraction(1)
    surplus = max(cash - full, Fraction())
    reserved, discarded_total = Fraction(), Fraction()
    diagnostics = []

    for order, status, active in orders:
        sid, signed = order.key[-1], order.shares
        buy_scaled = discarded = missing = unit = None
        discarded_usd = Fraction()
        if order.shares > 0:
            action = "BUY"
            buy_scaled = order.shares * scale
            signed = buy_scaled.numerator // buy_scaled.denominator
            discarded = buy_scaled - signed
            unit = units[sid]
            discarded_usd = discarded * unit
            missing = order.shares - signed
            reserved += signed * unit
            discarded_total += discarded_usd
        elif not active:
            action = "EXIT"
        elif order.shares < 0:
            action = "SELL"
        elif status == "HOLD":
            action = "HOLD"
        else:
            action = "UNCHANGED"
        diagnostics.append(dict(
            security_id=sid, action=action, rule_status=status, raw_signed=order.shares,
            cash_limited_signed=signed, scaled_buy_shares=text(buy_scaled),
            discarded_buy_shares=text(discarded), unit_with_fee_usd=text(unit),
            discarded_buy_usd=text(discarded_usd), missing_buy_shares=missing,
        ))

    unused = cash - reserved
    require(unused == discarded_total + surplus, (packet.model, packet.signal), "расхождение разложения остатка кассы")
    additions = {}
    for row in diagnostics:
        sid = row["security_id"]
        if row["missing_buy_shares"]:
            additions[sid] = units[sid]
        row["one_more_affordable"] = unused >= additions[sid] if sid in additions else None
    return dict(
        scale=text(scale), settled_usd=text(cash), required_full_cash_usd=text(full), reserve_usd=text(reserved),
        unused_usd=text(unused), discarded_buy_usd=text(discarded_total), surplus_usd=text(surplus),
        rows=diagnostics, additions=addition_bounds(additions, unused),
    )


def analyze(slot, bound, report, *, lock_sha256, targets_sha256) -> dict:
    """Проверить отдельные хеши и вернуть архивную диагностику либо отказ"""
    slot = slot if isinstance(slot, dict) else {}
    auth = feasibility.AUTHORIZATION
    model, signal = slot.get("model", ""), slot.get("signal", "")
    key = model, signal
    context = dict(model=model, signal=signal, slot=slot.get("slot", ""), scope="",
                   authorization=auth, submission="STOP")
    step = "slot"
    try:
        expected = feasibility.SLOTS.get(signal, {}).get(model)
        require(expected is not None and (slot.get("slot"), slot.get("path"), slot.get("authorization")) ==
                (expected, "nominal", auth), key, "слот вне закрепленного участка")
        scope = feasibility.ARCHIVE if signal == feasibility.JAN else feasibility.PREPARATION
        context["scope"] = scope
        step = "inventory"
        packet, active = feasibility._verify_bound(slot, bound, lock_sha256)
        context["packet_lock_sha256"] = lock_sha256
        step = "report"
        require(
            isinstance(report, dict) and (report.get("model"), report.get("signal"), report.get("scope"),
                                          report.get("authorization")) == (*key, scope, auth),
            key, "ответ другой книги, даты, области или допуска",
        )
        status = report.get("status")
        if status in ("STOP", "UNKNOWN"):
            require(
                report.keys() == feasibility.REPORT_KEY | {"step", "reason"} and targets_sha256 is None
                and all(isinstance(report[field], str) and report[field].strip() for field in ("step", "reason")),
                key, "отказ требует шага, причины и отсутствия целей",
            )
            return dict(context, status=status, step=report["step"], reason=report["reason"])
        require(scope == feasibility.ARCHIVE, key, "выдача количеств на 28.02 закрыта")
        require(status == "PASS" and report.keys() == feasibility.REPORT_KEY | {
            "packet_lock_sha256", "targets_sha256", "targets",
        }, key, "неверный формат архивного ответа")
        require(report["packet_lock_sha256"] == lock_sha256, key, "ответ привязан к другой описи")
        step = "targets"
        raw_targets = report["targets"]
        verify(raw_targets, targets_sha256, key, "внешний SHA-256 целей")
        require(report["targets_sha256"] == targets_sha256, key, "хеш целей в ответе отличается")
        result = calculate(packet, active, raw_targets)
        return dict(context, status="PASS", targets_sha256=targets_sha256, **result)
    except (ValueError, KeyError, TypeError, AttributeError, csv.Error, ArithmeticError) as error:
        issue = getattr(error, "key", ())
        return dict(context, status=getattr(error, "status", "STOP"), step=step, reason=str(error),
                    security_id=issue[2] if len(issue) == 3 else "")
