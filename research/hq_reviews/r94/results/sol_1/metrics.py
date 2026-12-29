"""Точные показатели книг по подготовленным окнам и дневным оценкам R94"""

import csv
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext
from fractions import Fraction
from hashlib import sha256
from io import StringIO
from pathlib import Path
import re
from typing import Callable


REVISION = "06b0e4cfadb88bb7b57d702f38baad4527b248ab"
ROUND = Path("research/hq_reviews/r94")
MANIFEST_SHA256 = "2923518be3600ae12fbb6720376db7e14c103c5ba97daa751c2d3073c6506179"
INPUTS = {
    str(ROUND / "shared/windows.csv"): "32129a4acc736792f9738a5636c171923d3144de24119b34bcf1030e923ae525",
    str(ROUND / "shared/days.csv"): "6b1cf05f8d21607e7b373e2c41c008a1bed9faa8bda903b3f73bc646adb9bca3",
}
YEARS = ("2019", "2020", "2021")
MODELS = ("B", "H", "M")
PARTS = tuple(map(str, range(13)))
WINDOWS = ("YEAR", "CORE", *PARTS)
PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
KEYS = tuple((year, window) for window in WINDOWS for year in YEARS)
WINDOW_FIELDS = {"year", "window", "model", "start", "end", "start_usd", "end_usd",
                 "buy_usd", "sell_usd", "submitted", "recorded", "missing"}
DAY_FIELDS = {"year", "model", "date", "nav_usd"}
START_NAV = Fraction(100_000)


@dataclass(frozen=True)
class Issue:
    status: str
    reason: str


def issue_status(issues: tuple[Issue, ...] | list[Issue]) -> str:
    if any(issue.status == "STOP" for issue in issues):
        return "STOP"
    return "UNKNOWN" if issues else "OK"


def reasons(issues: tuple[Issue, ...] | list[Issue]) -> str:
    return " | ".join(dict.fromkeys(issue.reason for issue in issues))


@dataclass
class Table:
    rows: dict
    duplicates: set
    issue: Issue | None = None

    def get(self, key: tuple[str, ...], source: str) -> tuple[dict | None, Issue | None]:
        if self.issue:
            return None, self.issue
        if key in self.duplicates:
            return None, Issue("STOP", f"{source} - повтор ключа {'/'.join(key)}")
        row = self.rows.get(key)
        if row is None:
            return None, Issue("UNKNOWN", f"{source} - нет строки {'/'.join(key)}")
        return row, None


def iso_day(value: str) -> str:
    if not value or date.fromisoformat(value).isoformat() != value:
        raise ValueError(f"неверная дата {value}")
    return value


def window_key(row: dict) -> tuple[str, str, str]:
    year, window, model = (row[k] for k in ("year", "window", "model"))
    if year not in YEARS or window not in WINDOWS or model not in MODELS:
        raise ValueError("ключ окна вне задания")
    return year, window, model


def day_key(row: dict) -> tuple[str, str, str]:
    year, model, day = row["year"], row["model"], iso_day(row["date"])
    if year not in YEARS or model not in MODELS or (day[:4] != year and day != f"{int(year)-1}-12-31"):
        raise ValueError("дневной ключ вне задания")
    return year, model, day


def index_csv(raw: bytes, required: set[str], key: Callable, source: str) -> Table:
    rows, duplicates = {}, set()
    try:
        reader = csv.DictReader(StringIO(raw.decode("utf-8"), newline=""), strict=True)
        header = reader.fieldnames or []
        if len(set(header)) != len(header):
            return Table({}, set(), Issue("STOP", f"{source} - повтор колонки"))
        if not required.issubset(header):
            return Table({}, set(), Issue("UNKNOWN", f"{source} - нет обязательных колонок"))
        for row in reader:
            if None in row:
                raise ValueError(f"лишнее поле на строке {reader.line_num}")
            item = key(row)
            if item in rows:
                duplicates.add(item)
            rows[item] = row
    except (csv.Error, UnicodeError, TypeError, ValueError) as error:
        return Table({}, set(), Issue("STOP", f"{source} - {error}"))
    return Table(rows, duplicates)


def load_inputs(root: Path) -> tuple[Table, Table, dict[str, str]]:
    tables, seen = [], {}
    specifications = ((WINDOW_FIELDS, window_key), (DAY_FIELDS, day_key))
    for (name, expected), (fields, key_function) in zip(INPUTS.items(), specifications, strict=True):
        try:
            raw = (root / name).read_bytes()
        except OSError:
            tables.append(Table({}, set(), Issue("UNKNOWN", f"{name} - файл недоступен")))
            continue
        actual = sha256(raw).hexdigest()
        if actual != expected:
            tables.append(Table({}, set(), Issue("STOP", f"{name} - не совпал SHA-256")))
            continue
        seen[name] = actual
        tables.append(index_csv(raw, fields, key_function, name))
    return tables[0], tables[1], seen


def parse_value(raw: dict, field: str, issues: list[Issue], label: str, *, integer=False, positive=False):
    value = raw.get(field)
    if value is None or value == "":
        issues.append(Issue("UNKNOWN", f"{label} - нет {field}"))
        return None
    pattern = r"[0-9]+" if integer else r"-?[0-9]+(?:\.[0-9]+)?"
    if not re.fullmatch(pattern, value):
        issues.append(Issue("STOP", f"{label} - неверное число {field}"))
        return None
    number = int(value) if integer else Fraction(value)
    if number < 0 or (positive and number == 0):
        issues.append(Issue("STOP", f"{label} - недопустимое число {field}"))
        return None
    return number


@dataclass(frozen=True)
class Drawdown:
    value: Fraction
    peak_date: str
    trough_date: str
    peak_usd: Fraction
    trough_usd: Fraction


def drawdown(path: list[tuple[str, Fraction]]) -> Drawdown:
    peak_date, peak = path[0]
    worst = Drawdown(Fraction(0), peak_date, peak_date, peak, peak)
    for day, nav in path:
        if nav > peak:
            peak_date, peak = day, nav
        loss = 1 - nav / peak
        if loss > worst.value:
            worst = Drawdown(loss, peak_date, day, peak, nav)
    return worst


@dataclass(frozen=True)
class Book:
    model: str
    start: str = ""
    end: str = ""
    start_nav: Fraction | None = None
    end_nav: Fraction | None = None
    growth: Fraction | None = None
    dd: Drawdown | None = None
    buy: Fraction | None = None
    sell: Fraction | None = None
    turnover: Fraction | None = None
    submitted: int | None = None
    recorded: int | None = None
    missing: int | None = None
    issues: tuple[Issue, ...] = ()

    @property
    def nominal(self) -> Fraction | None:
        return self.buy + self.sell if self.buy is not None and self.sell is not None else None

    @property
    def status(self) -> str:
        return issue_status(self.issues)

    @property
    def span(self) -> tuple[str, str]:
        return self.start, self.end


def nav_path(days: Table, calendar: dict[str, set[str]], year: str, model: str, start: str, end: str,
             issues: list[Issue]) -> tuple[list[tuple[str, Fraction]], bool]:
    if days.issue:
        issues.append(days.issue)
        return [], False
    labels = sorted({start, end, *(day for day in calendar.get(year, set()) if start <= day <= end)})
    path = []
    for day in labels:
        raw, issue = days.get((year, model, day), "days.csv")
        if issue:
            issues.append(issue)
            continue
        nav = parse_value(raw, "nav_usd", issues, f"{year}/{model}/{day}", positive=True)
        if nav is not None:
            path.append((day, nav))
    return path, len(path) == len(labels)


def book_metrics(year: str, window: str, model: str, windows: Table, days: Table,
                 calendar: dict[str, set[str]]) -> Book:
    raw, input_issue = windows.get((year, window, model), "windows.csv")
    if input_issue:
        return Book(model, issues=(input_issue,))
    label = f"{year}/{window}/{model}"
    issues = []
    start, end = raw["start"] or "", raw["end"] or ""
    span_valid = False
    if not start or not end:
        issues.append(Issue("UNKNOWN", f"{label} - нет границы окна"))
    else:
        try:
            start, end = iso_day(start), iso_day(end)
            earliest = f"{int(year) - 1}-12-31"
            if not (earliest <= start < end and end[:4] == year and (window != "YEAR" or start == earliest)):
                raise ValueError("границы окна вне старта")
            span_valid = True
        except (ValueError, TypeError) as error:
            issues.append(Issue("STOP", f"{label} - {error}"))
            start, end = "", ""
    start_nav = parse_value(raw, "start_usd", issues, label, positive=True)
    end_nav = parse_value(raw, "end_usd", issues, label, positive=True)
    buy, sell = (parse_value(raw, name, issues, label) for name in ("buy_usd", "sell_usd"))
    submitted, recorded, missing = (parse_value(raw, name, issues, label, integer=True)
                                    for name in ("submitted", "recorded", "missing"))
    if None not in (submitted, recorded, missing) and submitted != recorded + missing:
        issues.append(Issue("STOP", f"{label} - число подач расходится с записанными и пропущенными"))
        buy, sell = None, None
    if window == "YEAR" and start_nav is not None and start_nav != START_NAV:
        issues.append(Issue("STOP", f"{label} - стартовая оценка YEAR отличается от 100 000 USD"))
        start_nav = None
    start_conflict = end_conflict = False
    path, complete_path = nav_path(days, calendar, year, model, start, end, issues) if span_valid else ([], False)
    if path:
        start_conflict = start_nav is not None and path[0][0] == start and path[0][1] != start_nav
        end_conflict = end_nav is not None and path[-1][0] == end and path[-1][1] != end_nav
        if start_conflict or end_conflict:
            issues.append(Issue("STOP", f"{label} - оценки на границе окна расходятся с дневными"))
    growth = end_nav / start_nav if span_valid and start_nav and end_nav and not (start_conflict or end_conflict) else None
    dd = drawdown(path) if complete_path and not (start_conflict or end_conflict) else None
    turnover = (buy + sell) / start_nav if span_valid and start_nav and buy is not None and sell is not None and not start_conflict else None
    return Book(model, start, end, start_nav, end_nav, growth, dd, buy, sell, turnover,
                submitted, recorded, missing, tuple(issues))


def build_books(windows: Table, days: Table) -> dict[tuple[str, str], list[Book]]:
    calendar: dict[str, set[str]] = {year: set() for year in YEARS}
    for year, _, day in days.rows:
        calendar[year].add(day)
    return {(year, window): [book_metrics(year, window, model, windows, days, calendar) for model in MODELS]
            for year, window in KEYS}


def decimal_value(value: Fraction) -> Decimal:
    return Decimal(value.numerator) / Decimal(value.denominator)


def log_bp(ratio: Fraction | None) -> str:
    if ratio is None:
        return ""
    with localcontext() as context:
        context.prec = 72
        return format(10_000 * decimal_value(ratio).ln(), ".12f")
