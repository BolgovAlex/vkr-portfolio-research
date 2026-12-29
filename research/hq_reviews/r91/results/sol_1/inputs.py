"""Подтвержденные закрытия, остатки и готовые границы трех стартов"""

from collections import defaultdict
import csv
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from hashlib import sha256
from io import StringIO
from pathlib import Path


REVISION = "d514967cf24541b1e4406b4f94a77ce922c656c6"
ROUND = Path("research/hq_reviews/r91")
MANIFEST = ROUND / "sol_1.sha256"
MANIFEST_HASH = "8914fa6524b61ce6a72e76ac719f51efb50f4c636a1a301be30a4366e0bf251f"
WINDOWS = ROUND / "shared/windows.csv"
DAILY = ROUND.parent / "r70/archive/daily.csv"
HOLDINGS = ROUND.parent / "r79/shared/holdings.csv"
SESSIONS = ROUND.parent / "r79/shared/sessions.csv"
YEARS = ("2019", "2020", "2021")
MODELS = ("H", "B", "M")
type DateKey = tuple[str, str]
type BookKey = tuple[str, str, str]
type Inventory = dict[str, int]


class InputError(ValueError):
    def __init__(self, source: str, reason: str) -> None:
        super().__init__(f"{source} - {reason}")
        self.source = source
        self.reason = reason


@dataclass(frozen=True)
class Diary:
    nav: Fraction
    position_count: int


@dataclass(frozen=True)
class Session:
    positions: int
    has_fills: bool


@dataclass(frozen=True)
class Book:
    pre: Inventory
    post: Inventory
    nav: Fraction
    archive_count: int
    registry_count: int
    has_fills: bool


@dataclass(frozen=True)
class Close:
    date: str
    books: tuple[Book, ...]


@dataclass(frozen=True)
class Window:
    name: str
    start: int
    end: int

    @property
    def transitions(self) -> int:
        return self.end - self.start


@dataclass(frozen=True)
class Start:
    year: str
    closes: tuple[Close, ...]
    windows: tuple[Window, ...]

    @property
    def boundaries(self) -> tuple[int, ...]:
        return self.windows[0].start, *(window.end for window in self.windows)

    def all_windows(self) -> tuple[Window, ...]:
        head, tail = self.windows[0], self.windows[-1]
        return Window("YEAR", head.start, tail.end), Window("CORE", head.end, tail.start), *self.windows


def pinned_bytes(root: Path, path: Path) -> bytes:
    try:
        return (root / path).read_bytes()
    except OSError as error:
        raise InputError(str(path), "вход недоступен") from error


def read_rows(raw: bytes, columns: tuple[str, ...], path: Path) -> list[dict[str, str]]:
    try:
        reader = csv.DictReader(StringIO(raw.decode("utf-8"), newline=""), strict=True)
        if reader.fieldnames != list(columns):
            raise InputError(str(path), "не совпали поля и их порядок")
        rows = list(reader)
        if any(None in row or None in row.values() for row in rows):
            raise InputError(str(path), "неверное число полей")
        return rows
    except (UnicodeError, csv.Error) as error:
        raise InputError(str(path), "неверная структура CSV") from error


def nonnegative(text: str) -> int:
    if not text.isascii() or not text.isdecimal():
        raise ValueError(f"нужное неотрицательное целое отсутствует или неверно - {text!r}")
    return int(text)


def iso(text: str) -> str:
    if date.fromisoformat(text).isoformat() != text:
        raise ValueError(f"неверная дата {text}")
    return text


def date_key(row: dict[str, str]) -> DateKey:
    year, close = row["year"], iso(row["date"])
    if year not in YEARS:
        raise ValueError(f"неверный год старта {year}")
    return year, close


def book_key(row: dict[str, str]) -> BookKey:
    year, close = date_key(row)
    if row["model"] not in MODELS:
        raise ValueError("неизвестная книга")
    return year, close, row["model"]


def index_daily(rows: list[dict[str, str]]) -> dict[BookKey, Diary]:
    result = {}
    for row in rows:
        key = book_key(row)
        nav = Fraction(row["nav_usd"])
        if key in result or nav <= 0:
            raise InputError(str(key), "повтор дневного счета или неположительный NAV")
        result[key] = Diary(nav, nonnegative(row["position_count"]))
    return result


def index_sessions(rows: list[dict[str, str]]) -> dict[BookKey, Session]:
    result = {}
    for row in rows:
        key = book_key(row)
        if key in result or row["signal"] not in ("0", "1") or row["has_fills"] not in ("0", "1"):
            raise InputError(str(key), "повтор сессии или неверный признак")
        result[key] = Session(nonnegative(row["positions"]), row["has_fills"] == "1")
    return result


def index_holdings(rows: list[dict[str, str]], allowed: set[DateKey]) -> dict[BookKey, tuple[Inventory, Inventory]]:
    result: dict[BookKey, tuple[Inventory, Inventory]] = {}
    seen = set()
    for row in rows:
        year, close = date_key(row)
        security = row["security_id"]
        key = (year, close, security)
        if not security or key in seen or (year, close) not in allowed:
            raise InputError(str(key), "повтор выпуска или непроверенное закрытие")
        seen.add(key)
        quantities = tuple((nonnegative(row[f"pre_{model}"]), nonnegative(row[f"post_{model}"])) for model in MODELS)
        if not any(a or b for a, b in quantities):
            raise InputError(str(key), "нулевая строка вне объединения положительных остатков")
        for model, (before, after) in zip(MODELS, quantities, strict=True):
            pre, post = result.setdefault((year, close, model), ({}, {}))
            if before:
                pre[security] = before
            if after:
                post[security] = after
    return result


def confirmed_closes(daily: dict[BookKey, Diary], registry: dict[BookKey, Session],
                     holdings: dict[BookKey, tuple[Inventory, Inventory]]) -> dict[str, tuple[Close, ...]]:
    if set(daily) != set(registry) or not set(holdings).issubset(daily):
        raise InputError(str(SESSIONS), "календарные ключи дневного счета и регистра расходятся")
    by_year: dict[str, set[str]] = defaultdict(set)
    for year, close, _ in daily:
        by_year[year].add(close)
    if set(by_year) != set(YEARS):
        raise InputError(str(DAILY), "ожидались три старта")
    verified = {}
    for year in YEARS:
        previous: dict[str, Inventory] = {model: {} for model in MODELS}
        closes = []
        for dt in sorted(by_year[year]):
            books = []
            for model in MODELS:
                key = (year, dt, model)
                state, archive = registry.get(key), daily.get(key)
                if state is None or archive is None:
                    raise InputError(str(key), "закрытие подтверждено не для всех трех книг")
                pre, post = holdings.get(key, ({}, {}))
                if len(post) != archive.position_count or len(post) != state.positions:
                    raise InputError(str(key), f"в регистре {len(post)} положительных post при ожидаемых "
                                               f"{archive.position_count} по R70 и {state.positions} по R79")
                if pre != previous[model]:
                    raise InputError(str(key), "pre отличается от post предыдущего закрытия этого старта")
                if not closes and post:
                    raise InputError(str(key), "первое состояние старта должно быть без позиций")
                books.append(Book(pre, post, archive.nav, archive.position_count, state.positions, state.has_fills))
                previous[model] = post
            closes.append(Close(dt, tuple(books)))
        verified[year] = tuple(closes)
    return verified


def admitted_windows(rows: list[dict[str, str]], closes: dict[str, tuple[Close, ...]]) -> list[Start]:
    items = {}
    indexes = {year: {close.date: i for i, close in enumerate(daylist)} for year, daylist in closes.items()}
    for row in rows:
        year, period, model = row["year"], nonnegative(row["period"]), row["model"]
        key = (year, period, model)
        if key in items or year not in YEARS or model not in MODELS or not 0 <= period <= 12:
            raise InputError(str(key), "повтор либо неверное окно или книга")
        start, end = iso(row["start"]), iso(row["end"])
        mapped = indexes[year]
        if start not in mapped or end not in mapped or mapped[start] >= mapped[end]:
            raise InputError(str(key), "границы окна отсутствуют или перевернуты")
        a, b = mapped[start], mapped[end]
        tr = nonnegative(row["transitions"])
        kind = row["kind"]
        expected_kind = "opening" if period == 0 else "closing" if period == 12 else "complete"
        if tr != b - a or kind != expected_kind:
            raise InputError(str(key), "вид окна или число переходов расходится с расписанием")
        number = MODELS.index(model)
        if (Fraction(row["start_usd"]) != closes[year][a].books[number].nav
                or Fraction(row["end_usd"]) != closes[year][b].books[number].nav):
            raise InputError(str(key), "NAV границы расходится с дневным счетом")
        items[key] = Window(str(period), a, b)

    expected = {(year, period, model) for year in YEARS for period in range(13) for model in MODELS}
    if set(items) != expected:
        raise InputError(str(WINDOWS), "нет полной сетки из 117 строк")
    starts = []
    for year in YEARS:
        windows = tuple(items[year, period, MODELS[0]] for period in range(13))
        if any(items[year, period, model] != windows[period] for period in range(13) for model in MODELS):
            raise InputError(year, "границы книг не совпали")
        if (windows[0].start != 0 or windows[-1].end != len(closes[year]) - 1
                or any(a.end != b.start for a, b in zip(windows, windows[1:]))):
            raise InputError(year, "сетка не покрывает смежные закрытия одного старта")
        starts.append(Start(year, closes[year], windows))
    return starts


def load(root: Path) -> tuple[list[Start], dict[str, str]]:
    manifest = pinned_bytes(root, MANIFEST)
    if sha256(manifest).hexdigest() != MANIFEST_HASH:
        raise InputError(str(MANIFEST), "не совпал SHA-256 описи")
    expected = {path: digest for digest, path in (line.split() for line in manifest.decode().splitlines())}
    blobs, used = {}, {}
    for path in (WINDOWS, DAILY, SESSIONS, HOLDINGS):
        raw = pinned_bytes(root, path)
        digest = sha256(raw).hexdigest()
        if digest != expected.get(str(path)):
            raise InputError(str(path), "не совпал SHA-256 входа")
        blobs[path] = raw
        used[str(path)] = digest
    windows = read_rows(blobs[WINDOWS], ("year", "period", "kind", "start", "end", "transitions",
                                        "model", "start_usd", "end_usd", "fee_usd"), WINDOWS)
    daily = read_rows(blobs[DAILY], ("year", "model", "date", "nav_usd", "settled_cash_usd", "unsettled_sales_usd",
                                    "dividend_receivables_usd", "marked_positions_usd", "position_count",
                                    "receivable_count", "drawdown"), DAILY)
    sessions = read_rows(blobs[SESSIONS], ("year", "date", "model", "positions", "signal", "has_fills"), SESSIONS)
    holdings = read_rows(blobs[HOLDINGS], ("year", "date", "security_id", "pre_H", "post_H", "pre_B", "post_B",
                                          "pre_M", "post_M"), HOLDINGS)
    try:
        diary = index_daily(daily)
        registry = index_sessions(sessions)
        holding_index = index_holdings(holdings, {(year, close) for year, close, _ in registry})
        checked = confirmed_closes(diary, registry, holding_index)
        return admitted_windows(windows, checked), used
    except InputError:
        raise
    except (ValueError, ZeroDivisionError) as error:
        raise InputError(str(ROUND), str(error)) from error
