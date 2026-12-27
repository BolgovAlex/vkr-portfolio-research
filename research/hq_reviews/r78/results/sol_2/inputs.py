"""Даты и оценки закрытий для полных интервалов прежней реализации."""

import csv
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from hashlib import sha256
from io import StringIO


BASE = "research/hq_reviews/r78"
SOURCE = "a8f9e38b6b6ebd6d7553b0bf5209d1171d1f83b0"
YEARS = ("2019", "2020", "2021")
MODELS = ("B", "H", "M")
PERIODS = f"{BASE}/shared/periods.csv"
DAILY = "research/hq_reviews/r70/archive/daily.csv"
MANIFEST = f"{BASE}/role.sha256"
MANIFEST_DIGEST = "67aa3f1623714da8b2c55fce16e5b6c0f429332844a1f7be7bd2176c92ae14f3"


@dataclass(frozen=True)
class Period:
    year: str
    i: int
    start: str
    end: str
    sessions: int


@dataclass(frozen=True)
class Issue:
    status: str
    reason: str


def iso_date(value):
    if date.fromisoformat(value).isoformat() != value:
        raise ValueError(f"Noncanonical date {value!r}")
    return value


def read_periods(rows):
    by_key = {}
    for row in rows:
        number = int(row["i"])
        if row["kind"] != "complete":
            if (number, row["kind"]) not in ((0, "opening"), (12, "closing")):
                raise ValueError(f"Unexpected period kind {row['year']}/{number}")
            continue
        year = row["year"]
        start, end = iso_date(row["start"]), iso_date(row["end"])
        sessions = int(row["sessions"])
        key = (year, number)
        if year not in YEARS or not 1 <= number <= 11 or key in by_key:
            raise ValueError(f"Unexpected or repeated complete period {key}")
        if not (start[:4] == end[:4] == year and start < end and sessions > 0):
            raise ValueError(f"Invalid period bounds {key}")
        by_key[key] = Period(year, number, start, end, sessions)

    expected = {(year, number) for year in YEARS for number in range(1, 12)}
    if set(by_key) != expected:
        raise ValueError(f"Missing complete periods {sorted(expected - set(by_key))}")
    for year, total in zip(YEARS, (231, 231, 230), strict=True):
        periods = [by_key[year, i] for i in range(1, 12)]
        if sum(p.sessions for p in periods) != total or any(
            prev.end != following.start for prev, following in zip(periods, periods[1:])
        ):
            raise ValueError(f"Noncontinuous or incomplete period grid for {year}")
    return [by_key[key] for key in sorted(by_key)]


def read_nav(rows, periods):
    first_last = {
        year: (min(p.start for p in periods if p.year == year), max(p.end for p in periods if p.year == year))
        for year in YEARS
    }
    series = {(year, model): {} for year in YEARS for model in MODELS}
    for row in rows:
        year, model = row["year"], row["model"]
        if (year, model) not in series:
            raise ValueError(f"Unexpected daily key {year}/{model}")
        day = iso_date(row["date"])
        left, right = first_last[year]
        if day < left or day > right:
            continue
        target = series[year, model]
        where = f"{year}/{model}/{day}"
        if day in target:
            target[day] = Issue("STOP", f"{where}: duplicate close")
            continue
        raw = row.get("nav_usd")
        if raw in (None, "", "UNKNOWN"):
            target[day] = Issue("UNKNOWN", f"{where}: missing NAV")
            continue
        try:
            target[day] = Fraction(raw)
        except (ValueError, ZeroDivisionError):
            target[day] = Issue("STOP", f"{where}: invalid NAV")
    return series


def load(root):
    manifest = (root / MANIFEST).read_bytes()
    if sha256(manifest).hexdigest() != MANIFEST_DIGEST:
        raise ValueError(f"SHA-256 differs for {MANIFEST}")
    pins = {}
    for line in manifest.decode("utf-8").splitlines():
        digest, relative = line.split("  ", 1)
        if relative in pins:
            raise ValueError(f"Repeated path in manifest: {relative}")
        pins[relative] = digest

    used = {MANIFEST: MANIFEST_DIGEST}

    def parse(relative):
        blob = (root / relative).read_bytes()
        digest = sha256(blob).hexdigest()
        if digest != pins.get(relative):
            raise ValueError(f"SHA-256 differs for {relative}")
        used[relative] = digest
        return csv.DictReader(StringIO(blob.decode("utf-8")))

    periods = read_periods(parse(PERIODS))
    return periods, read_nav(parse(DAILY), periods), used
