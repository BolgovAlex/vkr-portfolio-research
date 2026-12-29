"""Дневные остатки R70 и закрепленные границы R91."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext
from fractions import Fraction
from typing import NamedTuple


YEARS = (2019, 2020, 2021)
MODELS = ("H", "B", "M")
PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
KEY = ("year", "window", "start", "end")
WINDOWS = ("YEAR", "CORE", *(str(n) for n in range(13)))
STOCKS = ("cash", "sales", "rights", "equity", "nav")
SOURCE_STOCKS = ("settled_cash_usd", "unsettled_sales_usd", "dividend_receivables_usd",
                 "marked_positions_usd", "nav_usd")
SCREEN = (*KEY, "model", *(f"{name}_usd" for name in STOCKS))
UNKNOWN = "UNKNOWN"
STOP = "STOP"


class InputError(ValueError):
    def __init__(self, key, reason):
        self.key = "/".join(map(str, key)) if isinstance(key, tuple) else str(key)
        self.reason = reason
        super().__init__(f"{self.key} {reason}")


def require(condition, key, reason):
    if not condition:
        raise InputError(key, reason)


def integer(text, key):
    require(isinstance(text, str) and text.isascii() and text.isdecimal(),
            key, "EXPECTED_NONNEGATIVE_INTEGER")
    return int(text)


def amount(text, key):
    try:
        return Fraction(text)
    except (ValueError, TypeError, ZeroDivisionError):
        raise InputError(key, "INVALID_OR_MISSING_USD") from None


def day(text, key):
    try:
        value = date.fromisoformat(text)
    except (TypeError, ValueError):
        raise InputError(key, "INVALID_DATE") from None
    require(value.isoformat() == text, key, "INVALID_DATE")
    return value


def usd(value):
    """Точное конечное десятичное представление USD без экспоненты."""
    if value is None:
        return None
    if value.denominator == 1:
        return str(value.numerator)
    with localcontext() as ctx:
        ctx.prec = max(40, len(str(abs(value.numerator))) + value.denominator.bit_length() + 2)
        exact = Decimal(value.numerator) / Decimal(value.denominator)
    require(Fraction(exact) == value, "usd", "NO_FINITE_DECIMAL_USD")
    return format(exact, "f")


def percent(value):
    """Доля в процентах с округлением только при выдаче."""
    if value is None:
        return None
    percentage = value * 100
    with localcontext() as ctx:
        ctx.prec = max(50, len(str(abs(percentage.numerator))) + 20)
        return f"{Decimal(percentage.numerator) / Decimal(percentage.denominator):.12f}"


class Balances(NamedTuple):
    cash: Fraction
    sales: Fraction
    rights: Fraction
    equity: Fraction
    nav: Fraction

    @property
    def claims(self):
        return self.sales + self.rights

    @property
    def cash_sales(self):
        return self.cash + self.sales

    @property
    def cash_claims(self):
        return self.cash + self.claims

    def minus(self, other):
        return Balances(*(a - b for a, b in zip(self, other, strict=True)))


@dataclass(frozen=True, slots=True)
class Window:
    code: str
    left: int
    right: int

    @property
    def transitions(self):
        return self.right - self.left


@dataclass(frozen=True, slots=True)
class Archive:
    year: int
    dates: tuple
    states: tuple
    windows: tuple

    def window_key(self, window):
        return dict(zip(KEY, (self.year, window.code, self.dates[window.left], self.dates[window.right]), strict=True))

    def phases(self):
        phases = ("START",) + tuple(w.code for w in self.windows[2:] for _ in range(w.transitions))
        require(len(phases) == len(self.dates), self.year, "WINDOWS_DO_NOT_PARTITION_CLOSES")
        return phases


def _index_daily(rows):
    states = {}
    seen = {year: {m: set() for m in MODELS} for year in YEARS}
    for row in rows:
        year = integer(row["year"], "archive/year")
        model, stamp = row["model"], row["date"]
        key = (year, stamp, model)
        day(stamp, key)
        require(year in YEARS and model in MODELS, key, "UNEXPECTED_ARCHIVE_KEY")
        require(key not in states, key, "DUPLICATE_ARCHIVE_KEY")
        parts = Balances(*(amount(row[k], (*key, k)) for k in SOURCE_STOCKS))
        require(parts.nav > 0 and parts.sales >= 0 and parts.rights >= 0 and parts.equity >= 0,
                key, "INVALID_NAV_OR_COMPONENT")
        require(sum(parts[:4]) == parts.nav, key, "NAV_COMPONENT_MISMATCH")
        states[key] = parts
        seen[year][model].add(stamp)
    dates = {}
    for year, by_book in seen.items():
        first = by_book[MODELS[0]]
        require(first and all(by_book[m] == first for m in MODELS), year, "INCOMPLETE_SHARED_DAILY_DATES")
        dates[year] = tuple(sorted(first))
    return states, dates


def _index_windows(rows):
    wanted = {(y, n, m) for y in YEARS for n in range(13) for m in MODELS}
    index = {}
    for row in rows:
        year = integer(row["year"], "windows/year")
        n = integer(row["period"], (year, "period"))
        key = (year, n, row["model"])
        require(key in wanted, key, "UNEXPECTED_WINDOW_KEY")
        require(key not in index, key, "DUPLICATE_WINDOW_KEY")
        index[key] = row
    if absent := wanted - index.keys():
        raise InputError(min(absent), "MISSING_WINDOW_KEY")
    return index


def _book_window(row, key, ix, states):
    year, n, model = key
    start, end = row["start"], row["end"]
    start_day, end_day = day(start, key), day(end, key)
    kind = "opening" if n == 0 else "closing" if n == 12 else "complete"
    require(row["kind"] == kind and start_day < end_day and end_day.year == year
            and start_day.year == (year - 1 if n == 0 else year), key, "WINDOW_DATE_OR_KIND_MISMATCH")
    require(start in ix and end in ix, key, "WINDOW_CLOSE_MISSING")
    lo, hi = ix[start], ix[end]
    require(hi - lo == integer(row["transitions"], key), key, "WINDOW_TRANSITION_COUNT_MISMATCH")
    a, b = states[lo][MODELS.index(model)], states[hi][MODELS.index(model)]
    require(a.nav == amount(row["start_usd"], key) and b.nav == amount(row["end_usd"], key),
            key, "WINDOW_NAV_MISMATCH")
    return lo, hi


def assemble(daily, windows):
    by_key, by_year = _index_daily(daily)
    schedule = _index_windows(windows)
    result = []
    for year in YEARS:
        dates = by_year[year]
        ix = {d: i for i, d in enumerate(dates)}
        states = tuple(tuple(by_key[year, d, m] for m in MODELS) for d in dates)
        periods = []
        for n in range(13):
            ends = {_book_window(schedule[year, n, m], (year, n, m), ix, states) for m in MODELS}
            require(len(ends) == 1, (year, n), "BOOKS_HAVE_DIFFERENT_WINDOW_BOUNDS")
            lo, hi = next(iter(ends))
            require(lo == (periods[-1].right if periods else 0), (year, n), "BROKEN_WINDOW_CHAIN")
            periods.append(Window(str(n), lo, hi))
        require(periods[-1].right == len(dates) - 1, year, "YEAR_END_CLOSE_MISMATCH")
        require(all(a.nav == 100000 for a in states[0]), year, "INITIAL_NAV_MISMATCH")
        year_window = Window("YEAR", periods[0].left, periods[-1].right)
        core = Window("CORE", periods[1].left, periods[11].right)
        result.append(Archive(year, dates, states, (year_window, core, *periods)))
    return tuple(result)


def compare_sign(value, reference):
    if not reference:
        return "BOTH_ZERO" if not value else "NAV_ZERO"
    if not value:
        return "COMPONENT_ZERO"
    return "ALIGNED" if (value > 0) == (reference > 0) else "OPPOSITE"


def relations(balances):
    return tuple(compare_sign(value, balances.nav) for value in (balances.cash, balances.cash_sales,
                                                                 balances.cash_claims))


def shares(balances):
    return tuple(amount / balances.nav for amount in balances[:4])
