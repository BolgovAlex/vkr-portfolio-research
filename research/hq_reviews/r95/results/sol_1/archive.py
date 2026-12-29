"""Подтвержденные даты, номиналы и признаки базы в производных таблицах R95"""

import csv
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from hashlib import sha256
from io import StringIO
from pathlib import Path
import re
from typing import Callable


REVISION = "a3ec951c215cd1f6594c767f945606b6074690cc"
ROUND = Path("research/hq_reviews/r95")
MANIFEST_SHA256 = "0fe15e537b489632b5b42e22c3636d5d96b0af6c6443c9b01f3fda1f4eacf853"
MONTHS = str(ROUND / "shared/months.csv")
PACKETS = str(ROUND / "shared/packets.csv")
DAYS = "research/hq_reviews/r94/shared/days.csv"
INPUTS = {
    MONTHS: "b310a96d849d1906a7d17e143f7132908ab0c229a1c9b6721888d502892c302a",
    PACKETS: "057db6042bd8cdcf2b0130249e47aa25e202c98a3049fb7bfb7edcd8111ed95a",
    DAYS: "6b1cf05f8d21607e7b373e2c41c008a1bed9faa8bda903b3f73bc646adb9bca3",
}
YEARS = ("2019", "2020", "2021")
MODELS = ("B", "H", "M")
PAIRS = (("B", "M"), ("B", "H"), ("H", "M"))
NUMBERS = range(1, 13)
MONTH_LABELS = frozenset(map(str, NUMBERS))
START_BASE = Fraction(100_000)
ZERO = Fraction(0)
COUNT_FIELDS = ("submitted", "recorded", "missing")
COMMON_FIELDS = {"year", "model", "month", "start", "end", "transitions", *COUNT_FIELDS}
MONTH_FIELDS = COMMON_FIELDS | {"start_nav_usd", "end_nav_usd"}
PACKET_FIELDS = COMMON_FIELDS | {"execution", "buy_usd", "sell_usd", "gross_usd", "fees_usd",
                                 "nav_after_usd", "pre_proxy_usd", "strict_status"}
DAY_FIELDS = {"year", "model", "date", "nav_usd"}


@dataclass(frozen=True)
class Issue:
    status: str
    reason: str


def status(issues) -> str:
    return "STOP" if any(item.status == "STOP" for item in issues) else "UNKNOWN" if issues else "OK"


def reasons(issues) -> str:
    return " | ".join(dict.fromkeys(item.reason for item in issues))


@dataclass
class Table:
    rows: dict
    duplicates: set
    issue: Issue | None = None

    def get(self, key: tuple, name: str):
        label = f"{name}/" + "/".join(map(str, key))
        if self.issue:
            return None, self.issue
        if key in self.duplicates:
            return None, Issue("STOP", f"{label} - повтор ключа")
        if key not in self.rows:
            return None, Issue("UNKNOWN", f"{label} - строка отсутствует")
        return self.rows[key], None


def year_start(year: str) -> str:
    return f"{int(year)-1}-12-31"


def iso_day(raw: str) -> str:
    value = date.fromisoformat(raw).isoformat()
    if value != raw:
        raise ValueError("дата вне ISO")
    return value


def month_key(row: dict) -> tuple:
    year, model, number = row["year"], row["model"], row["month"]
    if year not in YEARS or model not in MODELS or number not in MONTH_LABELS:
        raise ValueError("ключ месяца вне задания")
    return year, model, int(number)


def day_key(row: dict) -> tuple:
    year, model, day = row["year"], row["model"], iso_day(row["date"])
    if year not in YEARS or model not in MODELS or (day[:4] != year and day != year_start(year)):
        raise ValueError("дневной ключ вне задания")
    return year, model, day


def index_csv(raw: bytes, fields: set[str], key: Callable, name: str) -> Table:
    rows, duplicates = {}, set()
    try:
        reader = csv.DictReader(StringIO(raw.decode("utf-8"), newline=""), strict=True)
        columns = reader.fieldnames or []
        if len(set(columns)) != len(columns):
            return Table({}, set(), Issue("STOP", f"{name} - повтор колонки"))
        if not fields.issubset(columns):
            return Table({}, set(), Issue("UNKNOWN", f"{name} - нет обязательных колонок"))
        for row in reader:
            if None in row:
                raise ValueError(f"лишнее поле на строке {reader.line_num}")
            item = key(row)
            if item in rows:
                duplicates.add(item)
            rows[item] = row
    except (csv.Error, UnicodeError, TypeError, ValueError) as error:
        return Table({}, set(), Issue("STOP", f"{name} - {error}"))
    return Table(rows, duplicates)


def load_inputs(root: Path) -> tuple[dict[str, Table], dict[str, str]]:
    specs = {MONTHS: (MONTH_FIELDS, month_key), PACKETS: (PACKET_FIELDS, month_key), DAYS: (DAY_FIELDS, day_key)}
    tables, seen = {}, {}
    for name, digest in INPUTS.items():
        try:
            raw = (root / name).read_bytes()
        except OSError:
            tables[name] = Table({}, set(), Issue("UNKNOWN", f"{name} - файл недоступен"))
            continue
        if sha256(raw).hexdigest() != digest:
            tables[name] = Table({}, set(), Issue("STOP", f"{name} - не совпал SHA-256"))
            continue
        seen[name] = digest
        tables[name] = index_csv(raw, *specs[name], name)
    return tables, seen


def value(raw: dict, field: str, issues: list[Issue], label: str, *, integer=False, positive=False):
    item = raw.get(field)
    if item is None or item == "":
        issues.append(Issue("UNKNOWN", f"{label} - нет {field}"))
        return None
    pattern = r"[0-9]+" if integer else r"-?[0-9]+(?:\.[0-9]+|/[0-9]+)?"
    try:
        if not re.fullmatch(pattern, item):
            raise ValueError
        number = int(item) if integer else Fraction(item)
        if number < 0 or (positive and number == 0):
            raise ValueError
        return number
    except (ValueError, ZeroDivisionError, TypeError):
        issues.append(Issue("STOP", f"{label} - неверное число {field}"))
        return None


def dated(raw: dict, field: str, issues: list[Issue], label: str) -> str:
    item = raw.get(field)
    if item is None or item == "":
        issues.append(Issue("UNKNOWN", f"{label} - нет даты {field}"))
        return ""
    try:
        return iso_day(item)
    except (ValueError, TypeError):
        issues.append(Issue("STOP", f"{label} - неверная дата {field}"))
        return ""


def counts(raw: dict, issues: list[Issue], label: str):
    submitted, recorded, missing = (value(raw, field, issues, label, integer=True) for field in COUNT_FIELDS)
    if None not in (submitted, recorded, missing) and submitted != recorded + missing:
        issues.append(Issue("STOP", f"{label} - поданные строки расходятся с записанными и пропущенными"))
        return None, None, None
    return submitted, recorded, missing


def complete_sum(items):
    values = tuple(items)
    return None if None in values else sum(values)


@dataclass(frozen=True)
class Drawdown:
    value: Fraction
    peak_date: str
    trough_date: str
    peak_nav: Fraction
    trough_nav: Fraction


def drawdown(values: dict[str, Fraction]) -> Drawdown:
    dates = sorted(values)
    peak_date, peak = dates[0], values[dates[0]]
    result = Drawdown(ZERO, peak_date, peak_date, peak, peak)
    for day in dates:
        nav = values[day]
        if nav > peak:
            peak_date, peak = day, nav
        loss = 1 - nav / peak
        if loss > result.value:
            result = Drawdown(loss, peak_date, day, peak, nav)
    return result


@dataclass(frozen=True)
class Daily:
    dates: tuple[str, ...]
    navs: dict[str, Fraction]
    dd: Drawdown | None
    issues: tuple[Issue, ...]


def daily_path(table: Table, year: str, model: str, calendar: tuple[str, ...]) -> Daily:
    if table.issue:
        return Daily(calendar, {}, None, (table.issue,))
    label = f"days/{year}/{model}"
    issues, navs = [], {}
    if not calendar or calendar[0] != year_start(year) or calendar[-1] != f"{year}-12-31":
        issues.append(Issue("UNKNOWN", f"{label} - нет полной годовой границы"))
    for day in calendar:
        raw, issue = table.get((year, model, day), "days")
        if issue:
            issues.append(issue)
            continue
        nav = value(raw, "nav_usd", issues, f"{label}/{day}", positive=True)
        if nav is not None:
            navs[day] = nav
    if year_start(year) in navs and navs[year_start(year)] != START_BASE:
        issues.append(Issue("STOP", f"{label} - стартовая оценка не равна 100 000 USD"))
    return Daily(calendar, navs, drawdown(navs) if not issues else None, tuple(issues))


@dataclass(frozen=True)
class Month:
    start: str = ""
    end: str = ""
    start_nav: Fraction | None = None
    end_nav: Fraction | None = None
    transitions: int | None = None
    count: tuple = (None, None, None)
    issues: tuple[Issue, ...] = ()


def read_month(table: Table, year: str, model: str, number: int, daily: Daily) -> Month:
    raw, issue = table.get((year, model, number), "months")
    if issue:
        return Month(issues=(issue,))
    label = f"months/{year}/{model}/{number}"
    issues = []
    start = dated(raw, "start", issues, label)
    end = dated(raw, "end", issues, label)
    start_nav = value(raw, "start_nav_usd", issues, label, positive=True)
    end_nav = value(raw, "end_nav_usd", issues, label, positive=True)
    transitions = value(raw, "transitions", issues, label, integer=True, positive=True)
    count = counts(raw, issues, label)
    if (start and end and (start >= end or end[:7] != f"{year}-{number:02}")) or (number == 1 and start and start != year_start(year)):
        issues.append(Issue("STOP", f"{label} - неверная календарная граница"))
    if number == 1 and start_nav is not None and start_nav != START_BASE:
        issues.append(Issue("STOP", f"{label} - стартовая оценка не равна 100 000 USD"))
    for day, reported in ((start, start_nav), (end, end_nav)):
        if day in daily.navs and reported is not None and daily.navs[day] != reported:
            issues.append(Issue("STOP", f"{label}/{day} - оценка расходится с дневной"))
    if daily.dd is not None and start and end:
        in_month = [day for day in daily.dates if day.startswith(f"{year}-{number:02}-")]
        covered = [day for day in daily.dates if start < day <= end]
        if (not in_month or end != in_month[-1] or start not in daily.navs or covered != in_month
                or (transitions is not None and len(covered) != transitions)):
            issues.append(Issue("STOP", f"{label} - месяц расходится с полным календарем"))
    return Month(start, end, start_nav, end_nav, transitions, count, tuple(issues))


@dataclass(frozen=True)
class Batch:
    year: str
    model: str
    month: int
    execution: str = ""
    buy: Fraction | None = None
    sell: Fraction | None = None
    gross: Fraction | None = None
    fees: Fraction | None = None
    after: Fraction | None = None
    proxy: Fraction | None = None
    fixed: bool | None = None
    count: tuple = (None, None, None)
    issues: tuple[Issue, ...] = ()

    def start_turn(self, side="gross") -> Fraction | None:
        amount = getattr(self, side)
        return amount / START_BASE if amount is not None else None

    def proxy_turn(self, side="gross") -> Fraction | None:
        amount = getattr(self, side)
        return amount / self.proxy if amount is not None and self.proxy is not None else None


def read_batch(table: Table, year: str, model: str, number: int, month: Month, daily: Daily) -> Batch:
    raw, issue = table.get((year, model, number), "packets")
    if issue:
        return Batch(year, model, number, issues=(issue,))
    label = f"packets/{year}/{model}/{number}"
    issues = []
    start = dated(raw, "start", issues, label)
    end = dated(raw, "end", issues, label)
    execution = dated(raw, "execution", issues, label)
    transitions = value(raw, "transitions", issues, label, integer=True, positive=True)
    count = counts(raw, issues, label)
    same_month = (not (month.start and start) or month.start == start) and (not (month.end and end) or month.end == end)
    common_numbers = zip((transitions, *count), (month.transitions, *month.count), strict=True)
    if not same_month or any(a is not None and b is not None and a != b for a, b in common_numbers):
        issues.append(Issue("STOP", f"{label} - ключ или счетчики расходятся с окном месяца"))
    if start and end and execution:
        if not start < execution <= end or end[:7] != f"{year}-{number:02}":
            issues.append(Issue("STOP", f"{label} - исполнение вне календарного окна"))
        elif daily.dd is not None and execution != next((day for day in daily.dates if day > start), ""):
            issues.append(Issue("STOP", f"{label} - исполнение не относится к первому закрытию месяца"))
    period_invalid = status(issues) == "STOP" or not all((start, end, execution))
    buy, sell, gross, fees, after, proxy = (value(raw, field, issues, label, positive=field in ("nav_after_usd", "pre_proxy_usd"))
                                           for field in ("buy_usd", "sell_usd", "gross_usd", "fees_usd", "nav_after_usd", "pre_proxy_usd"))
    if None not in (buy, sell, gross) and gross != buy + sell:
        issues.append(Issue("STOP", f"{label} - номинал расходится с суммой сторон"))
        buy = sell = gross = None
    fixed = None
    declared = raw.get("strict_status")
    if not declared:
        issues.append(Issue("UNKNOWN", f"{label} - статус строгой базы отсутствует"))
    elif declared != ("OK" if number == 1 else "UNKNOWN"):
        issues.append(Issue("STOP", f"{label} - неожиданный статус строгой базы"))
    else:
        fixed = declared == "OK"
    if (after is not None and execution in daily.navs and daily.navs[execution] != after
            or None not in (after, fees, proxy) and proxy != after + fees
            or fixed and proxy is not None and proxy != START_BASE):
        issues.append(Issue("STOP", f"{label} - база расходится с подтвержденным закрытием или комиссией"))
        proxy = None
    if None in (after, fees):
        proxy = None
    if period_invalid:
        buy = sell = gross = proxy = None
    return Batch(year, model, number, execution, buy, sell, gross, fees, after, proxy, fixed, count, tuple(issues))


@dataclass(frozen=True)
class Book:
    year: str
    model: str
    batches: tuple[Batch, ...]
    dd: Drawdown | None
    growth: Fraction | None
    issues: tuple[Issue, ...]

    def start_turn(self, side="gross"):
        return complete_sum(batch.start_turn(side) for batch in self.batches)

    def proxy_turn(self, side="gross"):
        return complete_sum(batch.proxy_turn(side) for batch in self.batches)

    def split(self) -> tuple[Fraction, Fraction] | None:
        fixed, uncertain = ZERO, ZERO
        for batch in self.batches:
            part = batch.proxy_turn()
            if batch.fixed is None or part is None:
                return None
            if batch.fixed:
                fixed += part
            else:
                uncertain += part
        return fixed, uncertain

    @property
    def counts(self) -> tuple:
        return tuple(complete_sum(batch.count[i] for batch in self.batches) for i in range(len(COUNT_FIELDS)))

    @property
    def strict_status(self) -> str:
        split = self.split()
        if split is None:
            return "STOP" if any(status(batch.issues) == "STOP" for batch in self.batches) else "UNKNOWN"
        return "UNKNOWN" if split[1] else "OK"


def build_books(tables: dict[str, Table]) -> dict[tuple[str, str], Book]:
    result = {}
    for year in YEARS:
        calendar = tuple(sorted({day for given, _, day in tables[DAYS].rows if given == year}))
        for model in MODELS:
            daily = daily_path(tables[DAYS], year, model, calendar)
            months = [read_month(tables[MONTHS], year, model, number, daily) for number in NUMBERS]
            batches = tuple(read_batch(tables[PACKETS], year, model, number, month, daily)
                            for number, month in zip(NUMBERS, months, strict=True))
            month_issues = [item for month in months for item in month.issues]
            for left, right in zip(months, months[1:]):
                if (left.end and right.start and left.end != right.start
                        or left.end_nav is not None and right.start_nav is not None and left.end_nav != right.start_nav):
                    month_issues.append(Issue("STOP", f"months/{year}/{model} - нет непрерывности между закрытиями"))
            issues = (*daily.issues, *month_issues, *(item for batch in batches for item in batch.issues))
            growth = months[-1].end_nav / months[0].start_nav if not month_issues else None
            result[year, model] = Book(year, model, batches, daily.dd, growth, issues)
    return result
