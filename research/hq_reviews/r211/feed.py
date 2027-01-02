"""Годовые отрезки и вклады в разность логарифмов по уже закрытым счетам США"""

from decimal import Decimal as D
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
INPUTS = tuple(
    f"research/hq_reviews/r{r}/results/sol_2/output/{file}.csv"
    for r, file in (
        (133, "years"),
        (133, "horizons"),
        (134, "years"),
        (134, "decomposition"),
    )
)
PAIRS = ("B-H", "H-M", "H-E")
WINDOWS = {"STRICT": (270, "2019-06-28", 205), "FLAT": (300, "2021-12-31", 235)}
MODES = ("mean", "qr", "rq")
KEYS = ("fee", "q", "r")
BP = D(10000)
CENT = D("0.01")
START = D(100000)
RATE = D("0.0003")


def require(ok, why):
    if not ok:
        raise ValueError("STOP " + why)


def cases():
    return json.loads((HERE / "shared/years.json").read_bytes())


def components(year, mode="mean"):
    """Логарифмы, без множителя 10 000"""
    require(mode in MODES, "порядок замены")
    row = year["log_bp"]
    q, r = {
        "mean": ("equity_share", "selection"),
        "qr": ("q_first", "r_second"),
        "rq": ("q_second", "r_first"),
    }[mode]
    return {k: D(row[c]) / BP for k, c in zip(KEYS, ("fee", q, r))}


def factors(year):
    return tuple(D(year[k]["close"]) / D(year[k]["open"]) for k in ("left", "right"))


def logmean(x, y):
    """Положительное логарифмическое среднее, включая одинаковые множители"""
    x, y = D(x), D(y)
    require(min(x, y) > 0, "логарифмическое среднее")
    return x if x == y else (x - y) / (x / y).ln()
