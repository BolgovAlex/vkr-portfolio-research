"""Проверка дат, двух копий границ и состава NAV"""

from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from math import prod


F = Fraction
YEARS = ("2019", "2020", "2021")
MODELS = ("H", "B", "M")
PAIRS = (("B", "M"), ("B", "H"), ("H", "M"))
MODES = ("full", "no_rights", "no_sales", "neither")
PARTS = ("nav", "settled_cash", "unsettled_sales", "dividend_receivables", "marked_positions")


class InputError(ValueError):
    def __init__(self, key, reason, status="STOP"):
        self.status = status
        self.issue = {"key": str(key), "reason": reason}
        super().__init__(f"{status} {key} {reason}")


def require(condition, key, reason):
    if not condition:
        raise InputError(key, reason)


@dataclass(frozen=True, slots=True)
class Fact:
    value: object = None
    status: str = "OK"
    reason: str = ""


def missing(reason, status="UNKNOWN"):
    return Fact(None, status, reason)


def failure(facts):
    bad = [v for v in facts if v.status != "OK"]
    if bad:
        return missing(" | ".join(dict.fromkeys(v.reason for v in bad)),
                       "STOP" if any(v.status == "STOP" for v in bad) else "UNKNOWN")
    return None


def divide(left, right):
    error = failure((left, right))
    return error or Fact(left.value / right.value)


def multiply(facts):
    items = tuple(facts)
    return failure(items) or Fact(prod((v.value for v in items), start=F(1)))


def _number(text, key):
    if text in ("", None, "UNKNOWN"):
        return missing(f"{key} MISSING_AMOUNT")
    try:
        return Fact(F(text))
    except (ValueError, TypeError, ZeroDivisionError):
        return missing(f"{key} INVALID_AMOUNT", "STOP")


def _stamp(text, year, n, key):
    if text in ("", None, "UNKNOWN"):
        return missing(f"{key} MISSING_DATE")
    try:
        parsed = date.fromisoformat(text)
    except (ValueError, TypeError):
        return missing(f"{key} INVALID_DATE", "STOP")
    if n == 0:
        expected = f"{int(year) - 1}-12-31"
        correct = text == expected
    elif n == 12:
        correct = text == f"{year}-12-31"
    else:
        correct = parsed.year == int(year) and parsed.month == n and parsed.isoformat() == text
    return Fact(text) if correct else missing(f"{key} DATE_OUTSIDE_CALENDAR_BOUNDARY", "STOP")


def _copy(facts, key):
    error = failure(facts)
    if error is not None:
        return error
    if len({v.value for v in facts}) != 1:
        return missing(f"{key} INCONSISTENT_ADJACENT_MONTH_COPIES", "STOP")
    return facts[0]


@dataclass(frozen=True, slots=True)
class Boundary:
    date: Fact
    amounts: dict
    values: dict
    composition: Fact


def _boundary(parts, stamp, key, index):
    nav = parts["nav"]
    error = failure((stamp, nav))
    if error is None and (nav.value <= 0 or (index == 0 and nav.value != 100000)):
        error = missing(f"{key}/nav NONPOSITIVE_OR_INVALID_INITIAL_NAV", "STOP")
    nominal = error or nav
    component_error = failure(parts.values())
    if component_error is None:
        a = {name: cell.value for name, cell in parts.items()}
        s, r = a["unsettled_sales"], a["dividend_receivables"]
        if s < 0 or r < 0 or a["nav"] != sum(a[name] for name in PARTS[1:]):
            component_error = missing(f"{key} UNVERIFIED_NAV_COMPONENTS")
    composition = component_error or Fact(True)
    dependencies = failure((nominal, composition))
    values = {"full": nominal}
    for mode in MODES[1:]:
        if dependencies is not None:
            values[mode] = dependencies
        else:
            amount = nav.value
            if mode != "no_sales":
                amount -= parts["dividend_receivables"].value
            if mode != "no_rights":
                amount -= parts["unsettled_sales"].value
            values[mode] = Fact(amount) if amount > 0 else missing(f"{key}/{mode} NONPOSITIVE_ADJUSTED_VALUE")
    return Boundary(stamp, parts, values, composition)


def _missing_copy(status, reason):
    error = missing(reason, status)
    return error, dict.fromkeys(PARTS, error)


def _copies(index, month, model):
    row, status, reason = index
    if row is None:
        return _missing_copy(status, reason)
    year = row["year"]
    pos = "end" if int(row["month"]) == month else "start"
    key = f"{year}/{model}/{row['month']}/{pos}"
    return _stamp(row.get(pos), year, month, key), {
        k: _number(row.get(f"{pos}_{k}_usd"), f"{key}/{k}") for k in PARTS
    }


def _transitions(index, key):
    row, status, reason = index
    if row is None:
        return missing(reason, status)
    field = row.get("transitions")
    if field in (None, "", "UNKNOWN"):
        return missing(f"{key} MISSING_TRANSITIONS")
    if not isinstance(field, str) or not field.isascii() or not field.isdecimal() or int(field) <= 0:
        return missing(f"{key} INVALID_TRANSITIONS", "STOP")
    return Fact(int(field))


def build(rows):
    expected = {(y, m, n) for y in YEARS for m in MODELS for n in range(1, 13)}
    input_rows, duplicates, anomalies = {}, set(), []
    for row in rows:
        number = row.get("month")
        n = int(number) if isinstance(number, str) and number.isascii() and number.isdecimal() else None
        key = row.get("year"), row.get("model"), n
        if key not in expected:
            anomalies.append({"key": "/".join(map(str, key)), "reason": "UNEXPECTED_MONTH_KEY"})
        elif key in input_rows:
            duplicates.add(key)
        else:
            input_rows[key] = row
    indexed = {}
    for y, m, n in sorted(expected):
        key = y, m, n
        if key in duplicates:
            indexed[key] = None, "STOP", f"{y}/{m}/{n} DUPLICATE_MONTH_ROW"
        elif key not in input_rows:
            indexed[key] = None, "UNKNOWN", f"{y}/{m}/{n} MISSING_MONTH_ROW"
        else:
            indexed[key] = input_rows[key], "OK", ""

    bounds, transitions = {}, {}
    for y in YEARS:
        for m in MODELS:
            for n in range(13):
                adjacent = [i for i in (n, n + 1) if 1 <= i <= 12]
                copies = [_copies(indexed[y, m, i], n, m) for i in adjacent]
                key = f"{y}/{m}/boundary_{n}"
                stamp = _copy(tuple(st for st, _ in copies), key)
                parts = {p: _copy(tuple(data[p] for _, data in copies), f"{key}/{p}") for p in PARTS}
                bounds[y, m, n] = _boundary(parts, stamp, key, n)
            for n in range(1, 13):
                transitions[y, m, n] = _transitions(indexed[y, m, n], f"{y}/{m}/{n}")
    return bounds, transitions, anomalies


def same_date(left, right, key):
    return failure((left.date, right.date)) or (
        left.date if left.date.value == right.date.value else missing(f"{key} BOOK_CLOSING_DATES_DIFFER", "STOP")
    )


def pair_value(left, right, mode, key):
    common = same_date(left, right, key)
    return failure((common,)) or divide(left.values[mode], right.values[mode])


def pair_transitions(left, right, key):
    return failure((left, right)) or (
        left if left.value == right.value else missing(f"{key} BOOK_TRANSITION_COUNTS_DIFFER", "STOP")
    )
