"""Точная арифметика кандидатов денежных условий в их исходных единицах"""

from datetime import date
from fractions import Fraction


UNKNOWN = "UNKNOWN"


def iso_day(value):
    parsed = date.fromisoformat(value)
    if value != parsed.isoformat():
        raise ValueError(f"INVALID_DATE: {value!r}")
    return parsed


def nonnegative_int(value):
    if not isinstance(value, str) or not value.isascii() or not value.isdecimal():
        raise ValueError(f"INVALID_NONNEGATIVE_INTEGER: {value!r}")
    return int(value)


def issue_number(value):
    issue = nonnegative_int(value)
    if issue == 0:
        raise ValueError("ZERO_ISSUE")
    return issue


def optional_amount(value):
    if value in ("", UNKNOWN):
        return None
    try:
        amount = Fraction(value)
    except (ValueError, ZeroDivisionError) as exc:
        raise ValueError(f"INVALID_DECIMAL_OR_FRACTION: {value!r}") from exc
    if amount < 0:
        raise ValueError(f"NEGATIVE_AMOUNT: {value!r}")
    return amount


def claim(quantity, term):
    """Масштабирует два поля, сохраняя статус кандидата"""
    if type(quantity) is not int or quantity < 0:
        raise ValueError("INVALID_QUANTITY")
    fields = ("issue", "ex", "gross_per_historical_share", "provider_raw_usd", "status")
    if not isinstance(term, dict) or any(not isinstance(term.get(name), str) for name in fields):
        raise ValueError("INVALID_TERM_ROW")
    issue_number(term["issue"])
    iso_day(term["ex"])
    if not term["status"]:
        raise ValueError("EMPTY_TERM_STATUS")

    historical_rate = optional_amount(term["gross_per_historical_share"])
    raw_rate = optional_amount(term["provider_raw_usd"])
    historical = historical_rate * quantity if historical_rate is not None else None
    raw = raw_rate * quantity if raw_rate is not None else None
    if quantity == 0:
        historical = raw = 0
    difference = historical - raw if historical is not None and raw is not None else None
    return dict(
        historical_usd=historical, raw_usd=raw, difference_usd=difference,
        status=term["status"],
    )
