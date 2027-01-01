"""Конечный капитал на общей шкале из прежних состояний США"""

from dataclasses import dataclass
from fractions import Fraction as Q
from pathlib import Path
import csv

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
FILE = HERE / "shared" / "outcomes.csv"
INPUTS = (
    "research/hq_reviews/r194/shared/accounts.csv",
    "research/hq_reviews/r194/feed.py",
)
BOOKS = ("H", "B", "M", "E")
PAIRS = ("B-H", "H-M", "B-M", "H-E", "B-E", "M-E")
DIRECTIONS = PAIRS + tuple(x[::-1] for x in PAIRS)
YEARS = tuple(range(1997, 2019))
HORIZONS = (1, 5, 10)
CAPITAL = 100_000
TARGETS = (100_000, 75_000)
FIELDS = ("years", "start", "end", "ready", *BOOKS)


def require(condition, message):
    if not condition:
        raise ValueError(f"STOP {message}")


@dataclass(frozen=True)
class Outcome:
    years: int
    start: str
    end: str
    ready: int
    value: dict[str, Q]

    def includes(self, year):
        return int(self.start[:4]) < year <= int(self.end[:4])


def ratio(number):
    """Точное представление Fraction, пригодное для JSON"""
    require(type(number) in (Q, int), "точность числа")
    return str(number)


def decode(rows):
    by_years = {h: [] for h in HORIZONS}
    dates = {}
    for row in rows:
        require(set(row) == set(FIELDS) and all(row.values()), "поля")
        h = int(row["years"])
        require(h in by_years, "срок")
        y = 1996 + len(by_years[h])
        require(y + h <= YEARS[-1], "граница")
        for date, year in ((row["start"], y), (row["end"], y + h)):
            require(
                date[:7] == f"{year}-12" and date == dates.setdefault(year, date),
                "общая дата",
            )
        v = {b: Q(row[b]) for b in BOOKS}
        ready = int(row["ready"])
        require(min(v.values()) > 0 and 0 <= ready <= h * 12, "оценка")
        by_years[h].append(Outcome(h, row["start"], row["end"], ready, v))
    require(tuple(map(len, by_years.values())) == (22, 18, 13), "число отрезков")
    return {h: tuple(v) for h, v in by_years.items()}


def outcomes():
    with FILE.open(encoding="utf-8", newline="") as src:
        reader = csv.DictReader(src, strict=True)
        require(tuple(reader.fieldnames or ()) == FIELDS, "заголовок")
        return decode(reader)


def cases():
    for h, group in outcomes().items():
        for pair in DIRECTIONS:
            yield f"{pair}/{h}", group, pair[0], pair[-1]
