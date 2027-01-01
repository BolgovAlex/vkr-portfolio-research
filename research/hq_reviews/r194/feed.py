"""Опубликованные уровни капитала R133 с накопленными расходами и календарем допуска"""

import csv
from dataclasses import dataclass
from datetime import date
from fractions import Fraction as Q
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BOOKS = ("H", "B", "M", "E")
PAIRS = ("H-M", "B-H", "B-M", "H-E", "B-E", "M-E")
INPUTS = tuple("research/hq_reviews/r188/shared/R133-" + b + ".csv" for b in BOOKS) + (
    "research/hq_reviews/r190/shared/months.csv",
)
FILE = HERE / "shared" / "accounts.csv"
FIELDS = ("book", "date", "months", "ready", "nav_usd", "fees_usd")


@dataclass(frozen=True)
class Mark:
    date: str
    months: int
    ready: int
    nav: Q
    fees: Q


def rows(path):
    with path.open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src, strict=True))


def require(ok, label):
    if not ok:
        raise ValueError(f"STOP {label}")


def decode(data):
    require(len(data) == 96, "число оценок")
    result = {}
    for b in BOOKS:
        path = tuple(
            Mark(
                r["date"],
                int(r["months"]),
                int(r["ready"]),
                Q(r["nav_usd"]),
                Q(r["fees_usd"]),
            )
            for r in data
            if r["book"] == b
        )
        require(
            len(path) == 24 and path[0] == Mark("1996-12-31", 0, 0, Q(100000), Q(0)), b
        )
        require(path[-1].date == "2019-06-28" and path[-1].ready == 205, "граница")
        for i, (prev, cur) in enumerate(zip(path, path[1:]), 1):
            d = date.fromisoformat(cur.date)
            require(
                cur.months == min(12 * i, 270)
                and (d.year - 1996) * 12 + d.month - 12 == cur.months,
                (b, i),
            )
            require(
                0 <= cur.ready - prev.ready <= cur.months - prev.months
                and cur.nav > 0
                and cur.fees >= prev.fees,
                (b, i),
            )
        grid = tuple((x.date, x.ready) for x in path)
        if result:
            require(grid == common, "общие даты")
        else:
            common = grid
        result[b] = path
    return result


def books():
    return decode(rows(FILE))


def windows():
    """Индексы граничных оценок, полные годы и отдельный срез июня"""
    for j in range(1, 24):
        for i in range(j):
            yield i, j


def growth(path, i, j):
    return path[j].nav / path[i].nav
