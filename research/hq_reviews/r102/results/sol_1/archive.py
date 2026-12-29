"""Чтение разрешенной проекции дат и условных архивных ключей R102"""

import csv
import gzip
from dataclasses import dataclass
from datetime import date
from hashlib import file_digest
from pathlib import Path


REVISION = "4afdfa727c84db6fefa8a0b36273502a7303264c"
ROOT = Path("research/hq_reviews")
YEARS = (25, 35, 40, 50)
TIMELINE = ROOT / "r101/shared/timeline.csv"
REF = ROOT / "r102/reference"
SOURCES = (TIMELINE, REF / "calendar.csv", REF / "series.csv.gz", REF / "after.csv.gz")


def day(value):
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError(f"Неверная дата {value}")
    return parsed


def ordinal(when):
    return when.year * 12 + when.month - 1


def month_index(value):
    return ordinal(day(f"{value}-01"))


def month_text(index):
    year, offset = divmod(index, 12)
    return f"{year:04d}-{offset+1:02d}"


def opt_flag(value):
    if value == "1":
        return True
    if value == "0":
        return False
    if not value:
        return None
    raise ValueError(f"Неверный флаг {value}")


def opt_count(value):
    if not value:
        return None
    count = int(value)
    if count < 0:
        raise ValueError(f"Отрицательный счетчик {value}")
    return count


def insert(target, key, value, context):
    if key in target:
        raise ValueError(f"Дубликат {context} {key}")
    target[key] = value


@dataclass(frozen=True, slots=True)
class Decision:
    month: int
    return_month: int
    horizons: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Calendar:
    signal: date
    intervals: int | None


@dataclass(frozen=True, slots=True)
class Feature:
    spell: str | None
    history_adj: int | None
    sources253: int | None
    conflict: bool | None


@dataclass(frozen=True, slots=True)
class Outcome:
    month_end: date | None
    adj_end: bool | None
    member_end: bool | None
    same_source_end: bool | None


@dataclass(frozen=True, slots=True)
class Archive:
    decisions: tuple[Decision, ...]
    dates: dict[int, Calendar]
    series: dict[int, dict[str, Feature]]
    after: dict[int, dict[str, Outcome]]
    hashes: dict[str, str]


def read_timeline(rows):
    first = month_index("1971-12")
    out = []
    for i, row in enumerate(rows):
        month, following = month_index(row["month"]), month_index(row["return_month"])
        flags = tuple(opt_flag(row[f"y{years}"]) for years in YEARS)
        horizons = tuple(y for y, present in zip(YEARS, flags) if present)
        expected = tuple(y for y in YEARS if i >= (50-y)*12)
        if None in flags or month != first + i or following != month + 1 or horizons != expected:
            raise ValueError(f"Нарушена ось решений {row['month']}")
        out.append(Decision(month, following, horizons))
    if len(out) != 600:
        raise ValueError("Ожидалось 600 последовательных решений")
    return tuple(out)


def read_calendar(rows):
    out = {}
    for row in rows:
        when = day(row["signal"])
        insert(out, ordinal(when), Calendar(when, opt_count(row["intervals"])), "календаря")
    return out


def read_keyed(rows, calendar, convert, label):
    out = {}
    for row in rows:
        signal = day(row["signal"])
        month = ordinal(signal)
        known = calendar.get(month)
        key = row["series"]
        if not key or known is None or known.signal != signal:
            raise ValueError(f"Ключ {label} вне датированного снимка {signal} {key}")
        insert(out.setdefault(month, {}), key, convert(row), f"{label} {signal}")
    return out


def feature(row):
    adj = opt_count(row["history_adj"])
    if adj is not None and adj > 253:
        raise ValueError(f"История больше 253 в {row['signal']} {row['series']}")
    return Feature(row["spell"] or None, adj, opt_count(row["sources253"]), opt_flag(row["conflict"]))


def outcome(row):
    return Outcome(
        day(row["month_end"]) if row["month_end"] else None,
        opt_flag(row["adj_end"]), opt_flag(row["member_end"]), opt_flag(row["same_source_end"]),
    )


def load(repo):
    with (repo / TIMELINE).open(encoding="utf-8", newline="") as stream:
        timeline = read_timeline(csv.DictReader(stream))
    with (repo / REF / "calendar.csv").open(encoding="utf-8", newline="") as stream:
        calendar = read_calendar(csv.DictReader(stream))
    with gzip.open(repo / REF / "series.csv.gz", "rt", encoding="utf-8", newline="") as stream:
        series = read_keyed(csv.DictReader(stream), calendar, feature, "series")
    with gzip.open(repo / REF / "after.csv.gz", "rt", encoding="utf-8", newline="") as stream:
        after = read_keyed(csv.DictReader(stream), calendar, outcome, "after")

    for month, snapshot in series.items():
        stated = calendar[month].intervals
        if stated is None or len(snapshot) > stated:
            raise ValueError(f"Лишние ключи относительно календаря {month_text(month)}")
    for month, resolutions in after.items():
        given = calendar.get(month + 1)
        if resolutions.keys() - series.get(month, {}).keys():
            raise ValueError(f"Наблюдения без ключей на сигнале {month_text(month)}")
        for key, label in resolutions.items():
            if label.month_end is not None and (given is None or label.month_end != given.signal):
                raise ValueError(f"Конец периода не совпадает с календарем {month_text(month)} {key}")

    hashes = {}
    for path in SOURCES:
        with (repo / path).open("rb") as stream:
            hashes[str(path)] = file_digest(stream, "sha256").hexdigest()
    return Archive(timeline, calendar, series, after, hashes)
