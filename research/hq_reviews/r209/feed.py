"""R209. Денежная чувствительность на неизменных количествах"""

import json
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
BOOKS = ("H", "B", "M")
PAIRS = ("B-H", "B-M", "H-M")
EARLY = "MODEL"
LATE = "PLAN_CLOSE_3"
ALL = "ALL"
WINDOWS = (EARLY, LATE, ALL)
LEVELS = (0, 1, 5, 10, 25, 50, 100, 250, 500)
FIRST_SCENARIO = "2020-06-12"
USD = 1000000
CENT = 10000
FEE = 3
INPUTS = tuple(
    "research/hq_reviews/" + n
    for n in (
        "r205/shared/plans.json",
        "r205/shared/replies.json",
        "r208/shared/days.json",
    )
)


def require(ok, why):
    if not ok:
        raise ValueError("STOP " + why)


def load():
    return json.loads((HERE / "shared/observed.json").read_bytes())


def case(data, pair, window):
    require(pair in PAIRS and window in WINDOWS, "пара или интервал")
    l, r = pair.split("-")
    z = data["windows"][window]
    delta = z["change"][l] - z["change"][r]
    groups = {
        key: g
        for key, g in data["groups"].items()
        if (window == ALL or g["phase"] == window) and (l in g["qty"] or r in g["qty"])
    }
    return dict(
        id=pair + "/" + window,
        pair=pair,
        window=window,
        left=l,
        right=r,
        delta=delta,
        direction=(delta > 0) - (delta < 0),
        groups=groups,
        signals={b: data["signals"][b] for b in (l, r)},
    )


def cases():
    data = load()
    for pair in PAIRS:
        for window in WINDOWS:
            yield case(data, pair, window)


def ticks(g, bp, book=None):
    """Целое ухудшение в центах до общего либо отдельного предела"""
    require(type(bp) in (int, Fraction) and bp >= 0, "ставка")
    if book is not None:
        require(book in g["qty"], "нет сделки")
        cap = g["d"] * (g["limits"][book] - g["p"])
    else:
        cap = g["cap"]
    require(cap >= 0 and g["p"] > 0, "предел")
    return min(cap, g["p"] * bp // 10000)


def unit(g):
    """Расход в миллионных USD на сдвиг одной акции на один шаг"""
    require(g["d"] in (-1, 1), "сторона")
    return CENT + g["d"] * FEE


def coefficient(c, g):
    """Направленный расход левой книги относительно правой на один шаг"""
    return unit(g) * (g["qty"].get(c["left"], 0) - g["qty"].get(c["right"], 0))


def due(g):
    """Первая дата, в конце которой разность уже входит в деньги"""
    return g["date"] if g["d"] == 1 else g["settled"]
