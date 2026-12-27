"""Прием датированной панели и проверка полноты ключей Sol 1"""

import csv
import io
from collections import defaultdict
from dataclasses import dataclass
from datetime import date


YEARS = ("2019", "2020", "2021")
ENDS = {"2019": "2019-12-31", "2020": "2020-12-30", "2021": "2021-12-31"}
MARK_FIELDS = ("year", "signal", "security_id", "ordinal", "rows", "status", "reason", "cents")
CLOSE_FIELDS = ("year", "signal", "date", "security_id", "ordinal", "rows", "status", "reason", "cents", "event_rows")
EVENT_FIELDS = ("year", "signal", "date", "security_id", "trading", "kind", "rows", "status", "cash_usd", "ratio", "scheduled")


class TapeIssue(ValueError):
    def __init__(self, status, key, reason, scope):
        super().__init__(reason)
        self.details = dict(status=status, key=key, reason=reason, scope=scope)


def require(condition, key, reason, scope, status="STOP"):
    if not condition:
        raise TapeIssue(status, key, reason, scope)


@dataclass(frozen=True)
class Quote:
    cents: int | None
    status: str
    reason: str
    event_rows: int = 0


@dataclass(frozen=True)
class Event:
    kind: str
    status: str

    @property
    def supported(self) -> bool:
        return self.kind == "dividends" and self.status == "CONDITIONAL"


@dataclass(frozen=True)
class Day:
    date: str
    closes: dict[str, Quote]
    events: dict[str, tuple[Event, ...]]


@dataclass(frozen=True)
class Window:
    signal: str
    active: frozenset[str]
    marks: dict[str, Quote]
    days: tuple[Day, ...]


@dataclass(frozen=True)
class Start:
    year: str
    trading: tuple[str, ...]
    windows: tuple[Window, ...]


def csv_rows(data, columns, key):
    reader = csv.DictReader(io.StringIO(data.decode("utf-8")))
    require(reader.fieldnames == list(columns), key, "Поля расходятся с описью", "input")
    result = list(reader)
    require(all(None not in row and None not in row.values() for row in result),
            key, "Строка вне утвержденного формата", "input")
    return result


def by_year(rows, source):
    grouped = {year: [] for year in YEARS}
    for row in rows:
        year = row["year"]
        require(year in grouped, f"{source}/{year}", "Строка другого старта", "input")
        grouped[year].append(row)
    return grouped


def indexed(rows, fields, year, scope):
    values = {}
    for row in rows:
        key = tuple(row[field] for field in fields)
        require(key not in values, "/".join((year, *key)), f"Повтор ключа {scope}", year)
        values[key] = row
    return values


def price(row, ordinal, key, year):
    require(row["ordinal"] == ordinal, key, "Дневной или сигнальный состав расходится с R79", year)
    count = int(row["rows"])
    status, reason = row["status"], row["reason"]
    if status == "CONDITIONAL":
        cents = int(row["cents"])
        require(cents > 0 and count > 0 and reason == "OK", key, "Неверная условная цена", year)
    else:
        require(status == "UNKNOWN" and not row["cents"] and count >= 0 and reason in ("ABSENT", "BASIS"),
                key, "Неверное обозначение недоступной цены", year)
        cents = None
    event_count = int(row.get("event_rows", "0"))
    require(event_count >= 0, key, "Отрицательный счетчик событий", year)
    return Quote(cents, status, reason, event_count)


def trading_windows(year, calendar_rows, signals):
    dates = [row["date"] for row in calendar_rows]
    ordinals = [date.fromisoformat(day).toordinal() for day in dates]
    start = f"{int(year) - 1}-12-31"
    require(bool(dates) and dates[0] == start and dates[-1] == ENDS[year]
            and all(b == a + 1 for a, b in zip(ordinals, ordinals[1:])),
            year, "Календарные даты пропущены, повторены или переставлены", year)
    require(all(row[key] in ("0", "1") for row in calendar_rows for key in ("trading", "settlement", "signal")),
            year, "Неверный календарный признак", year)
    trading = tuple(row["date"] for row in calendar_rows if row["trading"] == "1")
    chosen = tuple(row["date"] for row in calendar_rows if row["signal"] == "1")
    require(len(trading) == 253 and len(signals) == 12 and chosen == signals
            and signals[0] == start and all(s in trading for s in signals),
            year, "Расходятся 252 перехода или 12 дат сигнала", year)
    bounds = [trading.index(s) for s in signals] + [len(trading) - 1]
    windows = {s: trading[lo + 1:hi + 1] for s, lo, hi in zip(signals, bounds[:-1], bounds[1:], strict=True)}
    require(all(windows.values()), year, "Пустое окно после сигнала", year)
    return trading, windows


def prepare_year(year, calendar_rows, signal_rows, active_rows, mark_rows, close_rows, event_rows):
    signals = tuple(row["signal"] for row in signal_rows)
    trading, windows = trading_windows(year, calendar_rows, signals)
    active = indexed(active_rows, ("signal", "security_id"), year, "active")
    marks = indexed(mark_rows, ("signal", "security_id"), year, "marks")
    closes = indexed(close_rows, ("signal", "date", "security_id"), year, "closes")
    events = defaultdict(list)
    for key, row in indexed(event_rows, ("signal", "date", "security_id", "kind"), year, "events").items():
        require(key[:3] in closes and row["trading"] == "1" and int(row["rows"]) > 0
                and row["status"] in ("CONDITIONAL", "STOP", "UNKNOWN"),
                "/".join((year, *key)), "Событие вне выданной строки торгового закрытия", year)
        events[key[:3]].append(Event(row["kind"], row["status"]))

    ever, result = set(), []
    for signal, days in windows.items():
        current = {sid: value["ordinal"] for (s, sid), value in active.items() if s == signal}
        require(len(current) == 16 and {int(i) for i in current.values()} == set(range(1, 17)),
                f"{year}/{signal}", "Неполный активный состав или неверный ordinal", year)
        ever.update(current)
        window_marks, window_days = {}, []
        for sid in sorted(ever):
            key = signal, sid
            loc = "/".join((year, *key))
            require(key in marks, loc, "Пропущен обязательный ключ панели marks", year)
            window_marks[sid] = price(marks.pop(key), current.get(sid, ""), loc, year)
        for day in days:
            day_closes, day_events = {}, {}
            for sid in sorted(ever):
                key = signal, day, sid
                loc = "/".join((year, *key))
                require(key in closes, loc, "Пропущен обязательный ключ панели closes", year)
                item = price(closes.pop(key), current.get(sid, ""), loc, year)
                related = tuple(events.pop(key, ()))
                require(item.event_rows == len(related), loc, "Счетчик событий расходится с таблицей", year)
                day_closes[sid] = item
                if related:
                    day_events[sid] = related
            window_days.append(Day(day, day_closes, day_events))
        result.append(Window(signal, frozenset(current), window_marks, tuple(window_days)))
    require(all(s in windows for s, _ in active), year, "Активная строка вне календаря сигнала", year)
    for name, unmatched in (("marks", marks), ("closes", closes), ("events", events)):
        if unmatched:
            key = next(iter(unmatched))
            raise TapeIssue("STOP", "/".join((year, *key)), f"Лишний ключ {name} вне накопленного состава", year)
    return Start(year, trading, tuple(result))
