"""Денежные права на входящие акции одной книги R122"""

from datetime import date
from fractions import Fraction


UNKNOWN = "UNKNOWN"
AFTER_WINDOW = "AFTER_WINDOW"


def iso_day(value):
    if not isinstance(value, str):
        raise ValueError(f"INVALID_R122_DATE: {value!r}")
    parsed = date.fromisoformat(value)
    if value != parsed.isoformat():
        raise ValueError(f"INVALID_R122_DATE: {value!r}")
    return parsed


def required(row, fields, label):
    if not isinstance(row, dict) or any(field not in row for field in fields):
        raise ValueError(f"MISSING_{label}_FIELD: {fields}")


def book_key(row, label):
    required(row, ("year", "model", "date"), label)
    year, model, when = row["year"], row["model"], row["date"]
    if year not in ("2019", "2020", "2021") or model not in ("H", "B", "M"):
        raise ValueError(f"INVALID_{label}_BOOK: {year!r}/{model!r}")
    iso_day(when)
    if not f"{int(year) - 1}-12-31" <= when <= f"{year}-12-31":
        raise ValueError(f"INVALID_{label}_BOOK_DATE: {year}/{model}/{when}")
    return year, model, when


def issue_key(value):
    if not isinstance(value, str) or not value.isascii() or not value.isdecimal() or int(value) <= 0:
        raise ValueError(f"INVALID_R122_ISSUE: {value!r}")
    return value


def optional_amount(value):
    if value in ("", UNKNOWN):
        return None
    if not isinstance(value, str):
        raise ValueError(f"INVALID_R122_AMOUNT: {value!r}")
    try:
        return Fraction(value)
    except (ValueError, ZeroDivisionError) as exc:
        raise ValueError(f"INVALID_R122_AMOUNT: {value!r}") from exc


def index_actions(actions, dates):
    index = {}
    for row in actions:
        required(row, ("issue", "date", "rate", "due"), "ACTION")
        issue, when = issue_key(row["issue"]), row["date"]
        iso_day(when)
        key = when, issue
        if when not in dates or key in index:
            raise ValueError(f"INVALID_OR_DUPLICATED_ACTION_KEY: {key}")
        rate, due = row["rate"], row["due"]
        if not isinstance(rate, str) or not isinstance(due, str):
            raise ValueError(f"INVALID_ACTION_FIELDS: {key}")
        if rate == due == "":
            index[key] = None
            continue
        amount = optional_amount(rate)
        if amount is not None and amount < 0:
            raise ValueError(f"NEGATIVE_DIVIDEND_RATE: {key}")
        if due in ("", UNKNOWN, AFTER_WINDOW):
            due = None
        else:
            iso_day(due)
        index[key] = amount, due
    return index


def accruals(calendar, inventory, actions):
    """Начисляет только по prior и сохраняет локальную неизвестность"""
    dates = {}
    for row in calendar:
        key = book_key(row, "CALENDAR")
        if key in dates:
            raise ValueError(f"DUPLICATE_CALENDAR_KEY: {key}")
        dates[key] = row
    if len({key[:2] for key in dates}) > 1:
        raise ValueError("MIXED_CALENDAR_BOOKS")

    prior_by_key = {}
    for row in inventory:
        key = book_key(row, "INVENTORY")
        required(row, ("prior",), "INVENTORY")
        if key not in dates or key in prior_by_key or not isinstance(row["prior"], dict):
            raise ValueError(f"INVALID_OR_DUPLICATED_INVENTORY_KEY: {key}")
        prior_by_key[key] = row["prior"]
    if dates.keys() != prior_by_key.keys():
        raise ValueError("INVENTORY_MISSING_CALENDAR_DATE")
    events = index_actions(actions, {key[2] for key in dates})

    result = []
    for year, model, when in sorted(dates):
        holdings = prior_by_key[year, model, when]
        claims, due = {}, {}
        for issue in sorted(holdings, key=issue_key):
            q = holdings[issue]
            if q is not None and (type(q) is not int or q < 0):
                raise ValueError(f"INVALID_PRIOR_QUANTITY: {(year, model, when, issue)}")
            if q == 0:
                continue
            terms = events.get((when, issue), (None, None))
            if terms is None:
                continue
            rate, planned = terms
            claims[issue] = q * rate if q is not None and rate is not None else None
            due[issue] = planned
        known = sum((amount for amount in claims.values() if amount is not None), Fraction(0))
        missing = [issue for issue, amount in claims.items() if amount is None]
        result.append(dict(
            year=year, model=model, date=when, known_earned=known,
            earned=None if missing else known, claims=claims, due=due, missing=missing,
        ))
    return result
