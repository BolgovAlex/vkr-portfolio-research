"""Календарные границы штаба и точные архивные состояния R70"""

import csv
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from fractions import Fraction as Q

YEARS = ("2019", "2020", "2021")
MODELS = ("H", "B", "M")
PAIRS = ("B-H", "H-M", "B-M")
WINDOWS = ("YEAR", "CORE", *map(str, range(13)))
SCREEN = ("year", "window", "start", "end", "pair", "left_growth_bp", "right_growth_bp",
          "diff_bp", "start_gap_usd", "end_gap_usd", "change_gap_usd")


def require(ok, reason):
    if not ok:
        raise ValueError(f"STOP: {reason}")


def records(path):
    with path.open(encoding="utf-8", newline="") as stream:
        yield from csv.DictReader(stream)


def usd(x):
    """Точная конечная десятичная запись без округления до центов"""
    d = x.denominator
    digits = 0
    while d != 1:
        if d % 10 == 0:
            d //= 10
        elif d % 2 == 0:
            d //= 2
        elif d % 5 == 0:
            d //= 5
        else:
            raise ValueError("STOP: nonterminating USD")
        digits += 1
    whole, rest = divmod(abs(x.numerator), x.denominator)
    suffix = f".{rest*10**digits//x.denominator:0{digits}d}" if digits else ""
    return ("-" if x < 0 else "") + str(whole) + suffix


@dataclass(frozen=True)
class Calendar:
    year: str
    dates: tuple[str, ...]
    nav: dict[str, tuple[Q, ...]]
    windows: dict[str, tuple[int, int]]
    period: tuple[int, ...]

    @property
    def transitions(self):
        return len(self.dates) - 1


def calendar(year, schedule, daily):
    dates = tuple(sorted(daily[year, "H"]))
    require(len(dates) > 1, "empty calendar")
    nav = {}
    for model in MODELS:
        amounts = daily[year, model]
        require(tuple(sorted(amounts)) == dates, f"closing dates {year} {model}")
        nav[model] = tuple(amounts[d] for d in dates)
        require(nav[model][0] == 100000 and min(nav[model]) > 0, f"NAV {year} {model}")
    indices = {d: i for i, d in enumerate(dates)}
    period = [-1]
    windows = {}
    for n in range(13):
        rows = [schedule[year, n, m] for m in MODELS]
        require(len({(r["start"], r["end"], r["transitions"]) for r in rows}) == 1,
                f"inconsistent windows {year} {n}")
        start, end = rows[0]["start"], rows[0]["end"]
        require(start in indices and end in indices, f"missing boundary {year} {n}")
        i, j = indices[start], indices[end]
        require(i == len(period)-1 and j > i and j-i == int(rows[0]["transitions"]),
                f"adjacency or transitions {year} {n}")
        for m, r in zip(MODELS, rows):
            require((nav[m][i], nav[m][j]) == (Q(r["start_usd"]), Q(r["end_usd"])),
                    f"window NAV {year} {m} {n}")
        windows[str(n)] = (i, j)
        period.extend([n]*(j-i))
    require(len(period) == len(dates), f"terminal boundary {year}")
    windows["YEAR"] = windows["0"][0], windows["12"][1]
    windows["CORE"] = windows["1"][0], windows["11"][1]
    return Calendar(year, dates, nav, windows, tuple(period))


def load(root):
    hq = root / "research/hq_reviews"
    schedule = {}
    for r in records(hq / "r91/shared/windows.csv"):
        n = int(r["period"])
        k = r["year"], n, r["model"]
        require(k not in schedule and r["kind"] == {0: "opening", 12: "closing"}.get(n, "complete"), k)
        schedule[k] = r
    expected = {(y, i, m) for y in YEARS for i in range(13) for m in MODELS}
    require(schedule.keys() == expected, "window keys")
    daily = defaultdict(dict)
    for r in records(hq / "r70/archive/daily.csv"):
        y, m, d = r["year"], r["model"], r["date"]
        require(y in YEARS and m in MODELS and d not in daily[y, m], (y, m, d))
        require(date.fromisoformat(d).isoformat() == d, f"date {d}")
        daily[y, m][d] = Q(r["nav_usd"])
    return [calendar(y, schedule, daily) for y in YEARS]
