"""Чтение выданных масок состава и отдельного слоя исторических концов"""

import csv
import gzip
from dataclasses import dataclass
from datetime import date
from hashlib import file_digest
from pathlib import Path


REVISION = "30aab08ef3d072174b981a27ac89838aca43eb7d"
ROOT = Path("research/hq_reviews/r103")
HORIZONS = (25, 35, 40, 50)
SIGNALS = ROOT / "shared/test_signal.csv"
SOURCES = tuple(ROOT / path for path in (
    "reference/calendar.csv", "reference/date_diff.csv", "reference/series.csv.gz",
    "reference/after.csv.gz", "shared/coverage.csv", "shared/test_signal.csv",
))


def as_date(text):
    value = date.fromisoformat(text)
    if value.isoformat() != text:
        raise ValueError(f"STOP: неканоническая дата {text}")
    return value


def ordinal(day):
    return day.year * 12 + day.month - 1


def month_index(text):
    return ordinal(as_date(text + "-01"))


def month_text(index):
    year, offset = divmod(index, 12)
    return f"{year:04d}-{offset+1:02d}"


def number(text):
    if not text:
        return None
    n = int(text)
    if n < 0:
        raise ValueError(f"STOP: отрицательный счетчик {text}")
    return n


def flag(text):
    if text == "1":
        return True
    if text == "0":
        return False
    if not text:
        return None
    raise ValueError(f"STOP: неизвестный флаг {text}")


def unique_add(container, key, item, kind):
    if key in container:
        raise ValueError(f"STOP: дубликат {kind} {key}")
    container[key] = item


@dataclass(frozen=True, slots=True)
class Calendar:
    signal: date
    intervals: int | None
    first253: date | None
    mask1990: bool | None


@dataclass(frozen=True, slots=True)
class Feature:
    spell: str | None
    history_adj: int | None
    sources253: int | None
    conflict: bool | None

    @property
    def p(self):
        if self.conflict is True or (self.history_adj is not None and self.history_adj != 253):
            return False
        return None if self.history_adj is None or self.conflict is None else True


@dataclass(frozen=True, slots=True)
class Outcome:
    month_end: date | None
    adj_end: bool | None
    member_end: bool | None
    same_source_end: bool | None


@dataclass(frozen=True, slots=True)
class Decision:
    signal: date
    return_month: int
    rows_ref: int | None
    p_ref: int | None
    h60_ref: int | None
    mask_ref: bool | None
    cut_ref: int | None


@dataclass(frozen=True, slots=True)
class Archive:
    decisions: tuple[Decision, ...]
    dates: dict[int, Calendar]
    features: dict[int, dict[str, Feature]]
    after: dict[int, dict[str, Outcome]]
    calendar_diffs: tuple
    hashes: dict[str, str]


def read_calendar(rows):
    out = {}
    for row in rows:
        day = as_date(row["signal"])
        first = as_date(row["first253"]) if row["first253"] else None
        unique_add(out, ordinal(day), Calendar(day, number(row["intervals"]), first, flag(row["mask1990"])),
                   "месяца календаря")
    return out


def read_decisions(rows, calendar):
    first = month_index("1971-12")
    out = []
    for row in rows:
        signal = as_date(row["signal"])
        month = ordinal(signal)
        following = month_index(row["return_month"])
        if month != first + len(out) or following != month + 1 or calendar[month].signal != signal:
            raise ValueError(f"STOP: нарушение оси решений {signal}")
        out.append(Decision(signal, following, number(row["rows"]), number(row["p"]),
                            number(row["h60"]), flag(row["full_mask"]), number(row["cut1996_h60"])))
    if len(out) != 600:
        raise ValueError("STOP: ожидалось 600 последовательных решений")
    return tuple(out)


def read_keyed(rows, calendar, parse, label):
    out = {}
    for row in rows:
        day = as_date(row["signal"])
        month = ordinal(day)
        code = row["series"]
        if month not in calendar or calendar[month].signal != day or not code:
            raise ValueError(f"STOP: ключ вне снимка {label} {day} {code}")
        unique_add(out.setdefault(month, {}), code, parse(row), f"{label} {day}")
    return out


def feature(row):
    adj = number(row["history_adj"])
    if adj is not None and adj > 253:
        raise ValueError(f"STOP: длина признака вне проекции {row['signal']} {row['series']}")
    return Feature(row["spell"] or None, adj, number(row["sources253"]), flag(row["conflict"]))


def outcome(row):
    return Outcome(as_date(row["month_end"]) if row["month_end"] else None,
                   flag(row["adj_end"]), flag(row["member_end"]), flag(row["same_source_end"]))


def load(repo):
    with (repo / ROOT / "reference/calendar.csv").open(newline="", encoding="utf-8") as file:
        dates = read_calendar(csv.DictReader(file))
    with (repo / ROOT / "shared/coverage.csv").open(newline="", encoding="utf-8") as file:
        decisions = read_decisions(csv.DictReader(file), dates)
    with gzip.open(repo / ROOT / "reference/series.csv.gz", "rt", newline="", encoding="utf-8") as file:
        features = read_keyed(csv.DictReader(file), dates, feature, "series")
    with gzip.open(repo / ROOT / "reference/after.csv.gz", "rt", newline="", encoding="utf-8") as file:
        after = read_keyed(csv.DictReader(file), dates, outcome, "after")
    with (repo / ROOT / "reference/date_diff.csv").open(newline="", encoding="utf-8") as file:
        diffs = tuple((as_date(row["date"]), flag(row["xnys"]), flag(row["in_archive"])) for row in csv.DictReader(file))

    for month, rows in features.items():
        declared = dates[month].intervals
        if declared is None or len(rows) > declared:
            raise ValueError(f"STOP: лишние ключи состава {month_text(month)}")
    for month, rows in after.items():
        if rows.keys() - features.get(month, {}).keys():
            raise ValueError(f"STOP: конец без ключа сигнала {month_text(month)}")
        for code, endpoint in rows.items():
            following = dates.get(month + 1)
            if endpoint.month_end is not None and (following is None or endpoint.month_end != following.signal):
                raise ValueError(f"STOP: неподходящая граница месяца {month_text(month)} {code}")
    hashes = {}
    for path in SOURCES:
        with (repo / path).open("rb") as file:
            hashes[str(path)] = file_digest(file, "sha256").hexdigest()
    return Archive(decisions, dates, features, after, diffs, hashes)
