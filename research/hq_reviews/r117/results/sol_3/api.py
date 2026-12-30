"""Локальная сверка денежного права по сохраненным строкам R68 и S04"""

from datetime import date
from fractions import Fraction


MICRO = 1_000_000
UNKNOWN = "UNKNOWN"


def require_fields(row, fields):
    if not isinstance(row, dict) or any(not isinstance(row.get(k), str) for k in fields):
        raise ValueError(f"INVALID_CSV_ROW: {', '.join(fields)}")


def day(value):
    parsed = date.fromisoformat(value)
    if value != parsed.isoformat():
        raise ValueError(f"INVALID_DATE: {value!r}")
    return parsed


def issue_number(value):
    if not value.isascii() or not value.isdecimal() or int(value) <= 0:
        raise ValueError(f"INVALID_ISSUE: {value!r}")
    return int(value)


def whole(value):
    if value in ("", UNKNOWN):
        return None
    if not value.isascii() or not value.isdecimal():
        raise ValueError(f"INVALID_NONNEGATIVE_INTEGER: {value!r}")
    return int(value)


def rate_value(value):
    if value in ("", UNKNOWN):
        return None
    try:
        rate = Fraction(value)
    except (ValueError, ZeroDivisionError) as exc:
        raise ValueError(f"INVALID_RATE: {value!r}") from exc
    if rate < 0:
        raise ValueError(f"NEGATIVE_RATE: {value!r}")
    return rate


def optional_term(value):
    if value in ("", UNKNOWN):
        return None
    if value != "AFTER_WINDOW":
        day(value)
    return value


def nominal_unit_available(session, origin):
    paths = whole(session["paths"])
    split = rate_value(session["split"])
    first_unknown = session["first_unknown"]
    if paths not in (0, 1, 2, None) or split == 0:
        raise ValueError(f"INVALID_SESSION_UNIT: {session['issue']}/{origin}")
    if first_unknown == UNKNOWN:
        return False
    unresolved = bool(first_unknown) and day(first_unknown) <= day(origin)
    return paths in (1, 2) and split == 1 and not unresolved


def accrual(earned, session):
    """Сравнивает записанную сумму с условным произведением ставки и старых акций"""
    require_fields(earned, ("date", "origin", "issue", "kind", "prior", "amount_micro"))
    require_fields(session, ("date", "issue", "paths", "split", "first_unknown", "rate"))
    origin = earned["origin"]
    day(origin)
    if (
        earned["kind"] != "earned"
        or earned["date"] != origin
        or session["date"] != origin
        or issue_number(earned["issue"]) != issue_number(session["issue"])
    ):
        raise ValueError(f"WRONG_ACCRUAL_KEY: {earned['issue']}/{origin}")

    quantity = whole(earned["prior"])
    amount = whole(earned["amount_micro"])
    observed = Fraction(amount, MICRO) if amount is not None else None
    rate = rate_value(session["rate"])
    unit_available = nominal_unit_available(session, origin)
    implied = None
    if quantity == 0:
        implied = 0
    elif quantity is not None and rate is not None and unit_available:
        implied = quantity * rate

    delta = implied - observed if implied is not None and observed is not None else None
    if delta is None:
        status = UNKNOWN
    elif delta:
        status = "DIFF"
    else:
        status = "ZERO_QUANTITY" if quantity == 0 else "MATCH"
    return dict(observed=observed, implied=implied, delta=delta, status=status)
