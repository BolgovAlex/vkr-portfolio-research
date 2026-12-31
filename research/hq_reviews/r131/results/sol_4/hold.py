"""Проверка старой позиции до точки соприкосновения двух якорей"""

from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

from r130.results.sol_2.study import holding_evidence

QUOTE = "conditional_nominal_vendor_close"


@dataclass(frozen=True)
class Holding:
    transfer: str
    reason: str
    first_day: str | None = None
    first_reason: str | None = None
    old_value: Fraction | None = None


def _positive(value):
    if type(value) not in (int, float, Decimal, Fraction):
        return None
    try:
        fraction = Fraction(str(value))
    except (ValueError, ZeroDivisionError, OverflowError):
        return None
    return fraction if fraction > 0 else None


def _price(row):
    if not row or row.get("quote") != QUOTE or row.get("basis_failure") is True:
        return None
    return _positive(row.get("price"))


def _old_diagnostics(days, older):
    index = {(row["date"], row["kind"]): row for row in older}
    if len(index) != len(older):
        raise ValueError("Повтор записи старого пути")
    start = days[0]
    entry = _price(index.get((start, "entry")))
    initial = _price(index.get((start, "path")))
    entry_agrees = entry is not None and initial == entry
    if entry is None:
        return entry_agrees, start, "NO_ENTRY_PROOF"
    for day in days:
        mark = index.get((day, "path"))
        if mark is None:
            return entry_agrees, day, "MISSING_OLD_SESSION"
        if mark.get("basis_failure") is not False or _positive(mark.get("factor")) is None:
            return entry_agrees, day, "PATH_BASIS_UNKNOWN"
        if _price(mark) is None:
            return entry_agrees, day, "OLD_MARK_UNKNOWN"
        if day == start and not entry_agrees:
            return entry_agrees, day, "ENTRY_PATH_CONFLICT"
    return entry_agrees, None, None


def assess_holding(start, end, security_id, quantity, days, older, newer, actions, frame_status):
    """Сохранить старую оценку и отдельно проверить перенос количества"""
    evidence = holding_evidence(start, end, security_id, days, older, newer, actions)
    entry_agrees, first_day, first_reason = _old_diagnostics(days, older)
    holder = evidence.get("old_holder_multiplier")
    price = evidence["old_price"]
    old_value = None
    if (
        entry_agrees and holder is not None and price is not None
        and evidence.get("old_price_basis") == "OLD_ANCHOR"
    ):
        old_value = quantity * price

    if frame_status == "RIGHT_CENSORED":
        return Holding("CENSORED", frame_status, first_day, first_reason, old_value)
    if frame_status != "OK":
        return Holding("UNKNOWN", frame_status, first_day, first_reason)

    if (
        evidence["old_full_price_path"] and evidence["quantity_ok"] is True
        and evidence["value_ok"] is True
    ):
        ratio = evidence["new_units_per_old_anchor_unit"]
        if ratio == holder == 1 and not evidence["documented_split"]:
            return Holding("UNCHANGED", "OK", old_value=old_value)
        transformed = quantity * ratio
        if transformed.denominator == 1:
            return Holding("ADJUSTED", "UNIT_CHANGE_CONFIRMED", old_value=old_value)
        return Holding("UNKNOWN", "FRACTIONAL_AFTER_CHANGE", days[-1], "FRACTIONAL_AFTER_CHANGE", old_value)

    reason = evidence["reason"]
    if reason == "OK":
        reason = "OLD_MARK_PATH_INCOMPLETE"
    if first_day is None and (
        reason in ("PRICE_CONFLICT", "SHARED_SPLIT_NOT_CONFIRMED")
        or evidence.get("old_quantity_reason") == "OK"
    ):
        first_day = days[-1]
        first_reason = (
            "NO_NEXT_EDGE_PATH"
            if reason == "NO_PATH" and evidence.get("old_quantity_reason") == "OK"
            else reason
        )
    return Holding("UNKNOWN", reason, first_day, first_reason or reason, old_value)
