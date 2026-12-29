"""Фиксированные знаменатели и проверка состава конечного NAV."""

from dataclasses import dataclass
from datetime import date
from fractions import Fraction

from geometry import Affine


YEARS = ("2019", "2020", "2021")
WINDOWS = ("YEAR", "CORE", *(str(n) for n in range(13)))
MODELS = ("H", "B", "M")
PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
KEY = ("year", "window", "start", "end")
MONEY = ("start_usd", "end_usd", "cash_usd", "sales_usd", "rights_usd", "equity_usd")


class InputError(ValueError):
    def __init__(self, key, reason, status="STOP"):
        self.status = status
        self.issue = {"key": key, "reason": reason}
        super().__init__(f"{status} {key} {reason}")


def require(condition, key, reason):
    if not condition:
        raise InputError(str(key), reason)


@dataclass(frozen=True, slots=True)
class Book:
    year: str
    window: str
    model: str
    start: str | None
    end: str | None
    amounts: dict
    issues: tuple

    @property
    def status(self):
        return "STOP" if any(status == "STOP" for status, _ in self.issues) else "UNKNOWN" if self.issues else "OK"

    @property
    def reason(self):
        return " | ".join(reason for _, reason in self.issues)

    @property
    def nominal(self):
        opening, closing = (self.amounts.get(k) for k in ("start_usd", "end_usd"))
        if opening is None or opening <= 0 or closing is None or closing < 0:
            return None
        return closing / opening

    @property
    def affine(self):
        if self.issues:
            return None
        a = self.amounts
        start = a["start_usd"]
        return Affine((a["cash_usd"] + a["equity_usd"]) / start,
                      a["sales_usd"] / start, a["rights_usd"] / start)

    @property
    def address(self):
        return f"{self.year}/{self.window}/{self.model}"


def _read_date(row, field, issues):
    value = row.get(field)
    if value in ("", None, "UNKNOWN"):
        issues.append(("UNKNOWN", f"MISSING_{field.upper()}"))
        return None
    try:
        if date.fromisoformat(value).isoformat() == value:
            return value
    except (ValueError, TypeError):
        pass
    issues.append(("STOP", f"INVALID_{field.upper()}"))
    return None


def _read_amount(row, name, issues):
    value = row.get(name)
    if value in ("", None, "UNKNOWN"):
        issues.append(("UNKNOWN", f"MISSING_{name.upper()}"))
        return None
    try:
        return Fraction(value)
    except (ValueError, TypeError, ZeroDivisionError):
        issues.append(("STOP", f"INVALID_{name.upper()}"))
        return None


def parse_book(key, row):
    year, window, model = key
    issues = []
    start, end = (_read_date(row, f, issues) for f in ("start", "end"))
    prior_year = int(year) - (window in ("YEAR", "0"))
    if start is not None and end is not None and not (start < end and start[:4] == str(prior_year)
                                                      and end[:4] == year):
        issues.append(("STOP", "WINDOW_DATES_OUTSIDE_YEAR"))
        start, end = None, None
    amounts = {name: _read_amount(row, name, issues) for name in MONEY}
    nav_a = amounts["start_usd"]
    nav_b = amounts["end_usd"]
    if nav_a is not None and (nav_a <= 0 or (window == "YEAR" and nav_a != 100000)):
        issues.append(("STOP", "INVALID_START_NAV"))
        amounts["start_usd"] = None
    if nav_b is not None and nav_b < 0:
        issues.append(("STOP", "INVALID_END_NAV"))
        amounts["end_usd"] = None
    for field in ("sales_usd", "rights_usd"):
        if amounts[field] is not None and amounts[field] < 0:
            issues.append(("STOP", f"NEGATIVE_{field.upper()}"))
    ending = tuple(amounts[f] for f in MONEY[2:])
    if nav_b is not None and None not in ending and nav_b != sum(ending):
        issues.append(("STOP", "NAV_COMPONENT_MISMATCH"))
    return Book(year, window, model, start, end, amounts, tuple(issues))


def grid(rows):
    expected = {(y, w, m) for y in YEARS for w in WINDOWS for m in MODELS}
    data, anomalies = {}, []
    duplicates = set()
    for row in rows:
        key = tuple(row.get(name) for name in ("year", "window", "model"))
        if key not in expected:
            anomalies.append({"key": "/".join(map(str, key)), "reason": "UNEXPECTED_INPUT_KEY"})
        elif key in data:
            duplicates.add(key)
        else:
            data[key] = row
    books = {}
    for w in WINDOWS:
        for y in YEARS:
            scoped = {}
            for m in MODELS:
                key = y, w, m
                if key in data and key not in duplicates:
                    scoped[m] = parse_book(key, data[key])
                else:
                    issue = ("STOP", "DUPLICATE_INPUT_KEY") if key in duplicates else ("UNKNOWN", "MISSING_BOOK_ROW")
                    scoped[m] = Book(*key, None, None, {}, (issue,))
            books[y, w] = scoped
    return books, anomalies


def scope(books):
    """Даты и статус зависимости, отдельно от наблюдаемых начальных и конечных сумм."""
    stamps = {(b.start, b.end) for b in books if b.start is not None and b.end is not None}
    reasons = [f"{b.address} {reason}" for b in books for _, reason in b.issues]
    if len(stamps) > 1:
        return None, None, "STOP", " | ".join((*reasons, "PAIR_DATES_MISMATCH"))
    start, end = next(iter(stamps), (None, None))
    statuses = {b.status for b in books}
    status = "STOP" if "STOP" in statuses else "UNKNOWN" if "UNKNOWN" in statuses else "OK"
    return start, end, status, " | ".join(reasons)
