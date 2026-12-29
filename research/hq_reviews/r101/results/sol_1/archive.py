"""Чтение датированных проекций R101 для совместной истории Марковица"""

import csv
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timezone
from hashlib import sha256
from io import StringIO
from pathlib import Path


REVISION = "2ec9bf49070d267c1ad6178c09c402a0d7a87e31"
ROOT = Path("research/hq_reviews/r101")
YEARS = (25, 35, 40, 50)
SOURCES = ("shared/timeline.csv", "reference/cohorts.csv", "shared/signals.csv", "shared/feedback.csv")


def month_index(value):
    month = date.fromisoformat(f"{value}-01")
    if month.strftime("%Y-%m") != value:
        raise ValueError(f"Месяц вне формата YYYY-MM {value}")
    return month.year * 12 + month.month - 1


def month_text(index):
    year, offset = divmod(index, 12)
    return f"{year:04d}-{offset+1:02d}"


def day(value):
    result = date.fromisoformat(value)
    if result.isoformat() != value:
        raise ValueError(f"Дата вне формата YYYY-MM-DD {value}")
    return result


def utc(value):
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError(f"Часовой пояс отсутствует {value}")
    return parsed.astimezone(timezone.utc)


def to_month(when):
    return when.year * 12 + when.month - 1


def flag(value):
    if value == "1":
        return True
    if value == "0":
        return False
    if value == "":
        return None
    raise ValueError(f"Неизвестный флаг {value}")


def unique_add(target, key, value, label):
    if key in target:
        raise ValueError(f"Дубликат {label} {key}")
    target[key] = value


@dataclass(frozen=True, slots=True)
class CalendarRow:
    month: int
    return_month: int
    windows: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Cohort:
    signal_date: date
    cutoff: datetime | None
    kind: str
    expected: int | None
    included: int | None


@dataclass(frozen=True, slots=True)
class Label:
    status: str
    end_date: date | None
    available_at: datetime | None


@dataclass(frozen=True, slots=True)
class Archive:
    calendar: tuple[CalendarRow, ...]
    cohorts: dict[int, Cohort]
    features: dict[int, dict[str, bool | None]]
    labels: dict[int, dict[str, Label]]
    hashes: dict[str, str]
    label_statuses: dict[str, int]


def read_calendar(rows):
    calendar = []
    first = month_index("1971-12")
    for offset, row in enumerate(rows):
        month = month_index(row["month"])
        following = month_index(row["return_month"])
        expected = tuple(years for years in YEARS if offset >= (50 - years) * 12)
        supplied = tuple(flag(row[f"y{years}"]) for years in YEARS)
        membership = tuple(years for years, present in zip(YEARS, supplied) if present)
        if None in supplied or month != first + offset or following != month + 1 or membership != expected:
            raise ValueError(f"Неверная ось решения на {row['month']}")
        calendar.append(CalendarRow(month, following, membership))
    if len(calendar) != 600 or calendar[-1].return_month != month_index("2021-12"):
        raise ValueError("Неполная ось 1971-12 ... 2021-11")
    return tuple(calendar)


def read_cohorts(rows):
    cohorts = {}
    for row in rows:
        date_given = day(row["signal_date"])
        cutoff = utc(row["signal_at_utc"]) if row["signal_at_utc"] else None
        if cutoff is not None and cutoff.date() != date_given:
            raise ValueError(f"Отсечка относится к другой дате {date_given}")
        original = int(row["original_admitted"]) if row["original_admitted"] else None
        excluded = int(row["quarantined_admissions"]) if row["quarantined_admissions"] else None
        included = original - excluded if None not in (original, excluded) else None
        expected = int(row["expected_cohort_positions"]) if row["expected_cohort_positions"] else None
        if (included is not None and included < 0) or (expected is not None and expected < 0):
            raise ValueError(f"Отрицательный счетчик состава {date_given}")
        cohort = Cohort(date_given, cutoff, row["membership_cohort"], expected, included)
        unique_add(cohorts, to_month(date_given), cohort, "COHORT_MONTH")
    return cohorts


def read_security_rows(rows, cohorts, label, value):
    by_month = {}
    for row in rows:
        when = day(row["signal_date"])
        month = to_month(when)
        security = row["security_id"]
        cohort = cohorts.get(month)
        if not security or cohort is None or cohort.signal_date != when:
            raise ValueError(f"Ключ {label} вне снимка {when} {security}")
        unique_add(by_month.setdefault(month, {}), security, value(row), f"{label} {when}")
    return by_month


def read_label(row):
    return Label(
        row["status"],
        day(row["label_end_date"]) if row["label_end_date"] else None,
        utc(row["available_at_utc"]) if row["available_at_utc"] else None,
    )


def load(repo):
    raw, hashes = {}, {}
    for name in SOURCES:
        path = repo / ROOT / name
        raw[name] = path.read_bytes()
        hashes[name] = sha256(raw[name]).hexdigest()
    tables = {
        name: csv.DictReader(StringIO(content.decode("utf-8"), newline="")) for name, content in raw.items()
    }
    calendar = read_calendar(tables["shared/timeline.csv"])
    cohorts = read_cohorts(tables["reference/cohorts.csv"])
    features = read_security_rows(
        tables["shared/signals.csv"], cohorts, "SIGNAL", lambda row: flag(row["price7"])
    )
    labels = read_security_rows(tables["shared/feedback.csv"], cohorts, "LABEL", read_label)
    for month, cohort in cohorts.items():
        feature_count = len(features.get(month, {}))
        if cohort.included is not None and feature_count > cohort.included:
            raise ValueError(f"Есть лишние ключи относительно проекции {cohort.signal_date}")
        if cohort.included == 0:
            features.setdefault(month, {})
    statuses = Counter(label.status for snapshot in labels.values() for label in snapshot.values())
    return Archive(calendar, cohorts, features, labels, hashes, dict(statuses))
