"""Разложение остатка кассы только для принятого архивного ответа R35"""
from fractions import Fraction

from research.hq_reviews.r20.results.sol_1 import run as rules
from research.hq_reviews.r26.results.sol_1.decision import HOLDINGS, MARKS
from research.hq_reviews.r26.results.sol_2.month_ledger import text
from research.hq_reviews.r29.results.sol_1.sources import TARGETS, rows
from research.hq_reviews.r35.results.sol_1 import feasibility


def breakdown(slot, bound, report, *, lock_sha256, targets_sha256) -> dict:
    """Вернуть точные диагностические суммы и строки либо исходный отказ R35"""
    accepted = feasibility.inspect(
        slot, bound, report, lock_sha256=lock_sha256, targets_sha256=targets_sha256,
    )
    if accepted["status"] != "PASS":
        return accepted

    packet = bound.packet
    key = packet.model, packet.signal
    holdings = {row["security_id"]: row for row in rows(packet.files["holdings.csv"], HOLDINGS)}
    active = {row["security_id"] for row in rows(packet.files["marks.csv"], MARKS) if row["active"] == "1"}
    cash = Fraction(accepted["settled_usd"])
    full_reserve = Fraction(accepted["required_full_cash_usd"])
    reserved = Fraction(accepted["cash_limited_reserve_usd"])
    scale = min(Fraction(1), cash / full_reserve) if full_reserve else Fraction(1)
    unused = cash - reserved
    surplus = max(cash - full_reserve, Fraction())
    discarded_total = checked_full = checked_reserved = Fraction()
    diagnostics = []

    for target in rows(report["targets"], TARGETS):
        sid = target["security_id"]
        position = holdings[sid]
        status = target["rule_status"]
        order = rules.raw_order(
            (*key, sid), (position["held_shares"], position["mark_usd"]),
            (status, target["target_shares"]),
        )
        signed = order.shares
        buy_scaled = discarded = missing = unit = extra_affordable = None
        discarded_usd = Fraction()
        if order.shares > 0:
            action = "BUY"
            buy_raw = order.shares
            buy_scaled = buy_raw * scale
            signed = buy_scaled.numerator // buy_scaled.denominator
            discarded = buy_scaled - signed
            unit = Fraction(order.limit_cents, 100) * rules.FEE_FACTOR
            discarded_usd = discarded * unit
            missing = buy_raw - signed
            extra_affordable = unused >= unit if missing else None
            checked_full += buy_raw * unit
            checked_reserved += signed * unit
            discarded_total += discarded_usd
        elif sid not in active:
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
            one_more_affordable=extra_affordable,
        ))

    context = {name: accepted[name] for name in (
        "model", "signal", "slot", "scope", "authorization", "submission", "packet_lock_sha256",
    )}
    if (checked_full, checked_reserved, discarded_total + surplus) != (full_reserve, reserved, unused):
        return dict(context, status="STOP", step="cash_breakdown", reason="расхождение разложения остатка кассы")
    return dict(
        context, status="PASS", targets_sha256=targets_sha256, scale=text(scale),
        settled_usd=text(cash), required_full_cash_usd=text(full_reserve), reserve_usd=text(reserved),
        unused_usd=text(unused), discarded_buy_usd=text(discarded_total), surplus_usd=text(surplus),
        rows=diagnostics,
    )
