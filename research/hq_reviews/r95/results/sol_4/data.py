"""Прием только дневных оценок, месяцев и партий из описи Sol 4"""

import csv
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from pathlib import Path

from account import ARCHIVE, Issue, Totals, combined

HQ = Path("research/hq_reviews")
SOURCE_SHA = "a3ec951c215cd1f6594c767f945606b6074690cc"
MANIFEST = HQ / "r95/sol_4.sha256"
MONTHS = HQ / "r95/shared/months.csv"
PACKETS = HQ / "r95/shared/packets.csv"
DAYS = HQ / "r94/shared/days.csv"
YEARS = ("2019", "2020", "2021")
MODELS = ("B", "H", "M")
PAIRS = (("B", "M"), ("B", "H"), ("H", "M"))
NUMBERS = range(1, 13)
INITIAL = Fraction(100_000)


def iso(value: str) -> str:
    if date.fromisoformat(value).isoformat() != value:
        raise ValueError(f"Непригодная дата: {value}")
    return value


def money(row, field: str) -> Fraction | None:
    raw = row.get(field)
    return Fraction(raw) if raw not in (None, "", "UNKNOWN") else None


def count(row, field: str) -> int | None:
    raw = row.get(field)
    return int(raw) if raw not in (None, "", "UNKNOWN") else None


@dataclass(frozen=True)
class Bounds:
    start: str
    end: str

    @classmethod
    def from_row(cls, row, year, number):
        start, end = iso(row["start"]), iso(row["end"])
        previous = f"{int(year) - 1}-12" if number == 1 else f"{year}-{number - 1:02d}"
        if start[:7] != previous or end[:7] != f"{year}-{number:02d}":
            raise ValueError(f"Не календарный месяц: {start}, {end}")
        return cls(start, end)

    def contains(self, day: str) -> bool:
        return self.start < day <= self.end


@dataclass(frozen=True)
class Counts:
    submitted: int | None
    recorded: int | None
    missing: int | None

    @classmethod
    def from_row(cls, row):
        return cls(*(count(row, name) for name in ("submitted", "recorded", "missing")))

    def issue(self) -> Issue | None:
        a, b, c = self.submitted, self.recorded, self.missing
        if a is None or b is None or c is None:
            return Issue("UNKNOWN", "ORDER_COUNTS_MISSING")
        if min(a, b, c) < 0 or a != b + c:
            return Issue("STOP", "ORDER_COUNTS_CONFLICT")
        return None


@dataclass(frozen=True)
class Month:
    ends: Bounds
    transitions: int | None
    orders: Counts
    start_nav: Fraction | None
    end_nav: Fraction | None
    start_cash: Fraction | None

    @classmethod
    def from_row(cls, row, year, number):
        return cls(Bounds.from_row(row, year, number), count(row, "transitions"), Counts.from_row(row),
                   *(money(row, name) for name in ("start_nav_usd", "end_nav_usd", "start_settled_cash_usd")))


@dataclass(frozen=True)
class Packet:
    ends: Bounds
    execution: str
    orders: Counts
    signal_cash: Fraction | None
    limit_buy: Fraction | None
    buy: Fraction | None
    sell: Fraction | None
    gross: Fraction | None
    fees: Fraction | None
    nav_after: Fraction | None

    @classmethod
    def from_row(cls, row, year, number):
        return cls(Bounds.from_row(row, year, number), iso(row["execution"]), Counts.from_row(row),
                   *(money(row, name) for name in ("signal_cash_usd", "buy_limits_usd", "buy_usd", "sell_usd",
                                                  "gross_usd", "fees_usd", "nav_after_usd")))

    @property
    def signal(self) -> str:
        return self.ends.start

    def cost(self) -> tuple[Totals | None, Issue | None]:
        buy, sell, gross, fees = self.buy, self.sell, self.gross, self.fees
        if buy is None or sell is None or gross is None or fees is None:
            return None, Issue("UNKNOWN", "PACKET_COST_MISSING")
        if min(buy, sell, gross, fees) < 0 or buy + sell != gross:
            return None, Issue("STOP", "PACKET_NOMINAL_CONFLICT")
        if fees != ARCHIVE * gross:
            return None, Issue("STOP", "ARCHIVE_3BP_MISMATCH")
        return Totals(buy, sell, fees), None


@dataclass(frozen=True)
class BookInput:
    year: str
    model: str
    months: dict[int, Month]
    packets: dict[int, Packet]
    days: dict[str, Fraction | None]
    calendar: tuple[str, ...]

    def costs_issue(self) -> Issue | None:
        issue = None
        for num in NUMBERS:
            p, m = self.packets.get(num), self.months.get(num)
            if p is None:
                issue = combined(issue, Issue("UNKNOWN", f"PACKET_MISSING_{num:02d}"))
                continue
            status = combined(p.orders.issue(), m.orders.issue() if m else None)
            if status is None and m is not None and m.orders != p.orders:
                status = Issue("STOP", "ORDER_COUNTS_CONFLICT")
            if status:
                issue = combined(issue, Issue(status.status, f"{status.reason}_{num:02d}"))
        return issue

    def valuation_issue(self) -> Issue | None:
        if not self.days or tuple(self.days) != self.calendar:
            return Issue("UNKNOWN", "DAILY_CALENDAR_INCOMPLETE")
        if any(value is None for value in self.days.values()):
            return Issue("UNKNOWN", "DAILY_NAV_MISSING")
        expected = self.calendar[0]
        if self.days[expected] != INITIAL:
            return Issue("STOP", "INITIAL_NAV_MISMATCH")
        for number in NUMBERS:
            month = self.months.get(number)
            if month is None or month.transitions is None:
                return Issue("UNKNOWN", f"MONTH_BOUNDS_OR_COUNT_MISSING_{number:02d}")
            ends = month.ends
            inside = [d for d in self.calendar if ends.contains(d)]
            if not inside or ends.end != inside[-1]:
                return Issue("UNKNOWN", f"MONTH_CLOSING_MISSING_{number:02d}")
            if ends.start != expected or inside[0][:7] != ends.end[:7] or len(inside) > month.transitions:
                return Issue("STOP", f"MONTH_CALENDAR_CONFLICT_{number:02d}")
            if len(inside) < month.transitions:
                return Issue("UNKNOWN", f"MONTH_CALENDAR_INCOMPLETE_{number:02d}")
            if month.start_nav is None or month.end_nav is None:
                return Issue("UNKNOWN", f"MONTH_NAV_MISSING_{number:02d}")
            if month.start_nav != self.days.get(ends.start) or month.end_nav != self.days.get(ends.end):
                return Issue("STOP", f"MONTH_NAV_CONFLICT_{number:02d}")
            packet = self.packets.get(number)
            if packet is not None:
                if packet.nav_after is None:
                    return Issue("UNKNOWN", f"EXECUTION_NAV_MISSING_{number:02d}")
                if packet.execution != inside[0] or packet.nav_after != self.days.get(packet.execution):
                    return Issue("STOP", f"EXECUTION_NAV_OR_DATE_CONFLICT_{number:02d}")
            expected = ends.end
        if expected != self.calendar[-1] or (self.year == "2020" and expected != "2020-12-31"):
            return Issue("STOP", "YEAR_END_CONFLICT")
        return None


def read(root: Path, file: Path):
    with (root / file).open(newline="", encoding="utf-8") as stream:
        yield from csv.DictReader(stream)


def monthly(root: Path, file: Path, record_type):
    records = defaultdict(dict)
    for row in read(root, file):
        year, model, number = row["year"], row["model"], int(row["month"])
        if year not in YEARS or model not in MODELS or number not in NUMBERS:
            raise ValueError(f"Неверный ключ месяца: {year}, {model}, {number}")
        group = records[year, model]
        if number in group:
            raise ValueError(f"Повторный ключ месяца: {year}, {model}, {number}")
        group[number] = record_type.from_row(row, year, number)
    return records


def load(root: Path) -> dict[tuple[str, str], BookInput]:
    months = monthly(root, MONTHS, Month)
    packets = monthly(root, PACKETS, Packet)
    daily, calendars = defaultdict(dict), defaultdict(set)
    for row in read(root, DAYS):
        year, model, day = row["year"], row["model"], iso(row["date"])
        if year not in YEARS or model not in MODELS or day in daily[year, model]:
            raise ValueError(f"Неверный или повторный дневной ключ: {year}, {model}, {day}")
        daily[year, model][day] = money(row, "nav_usd")
        calendars[year].add(day)
    return {(y, model): BookInput(y, model, months[y, model], packets[y, model],
                                  dict(sorted(daily[y, model].items())), tuple(sorted(calendars[y])))
            for y in YEARS for model in MODELS}
