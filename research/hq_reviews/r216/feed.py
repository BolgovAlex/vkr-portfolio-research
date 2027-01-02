"""Общие оценки на 13 датах и годовые множители в отдельном опыте"""

from fractions import Fraction as Q
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
INPUTS = tuple(
    "research/hq_reviews/" + n
    for n in (
        "r208/shared/days.json",
        "r179/acceptance/output/journal.csv",
        "r179/acceptance/output/periods.csv",
        "r133/results/sol_2/output/years.csv",
    )
)
BOOKS = ("H", "B", "M")
PAIRS = ("B-M", "B-H", "H-M")
USD = 1000000
START = "2019-12-31"
FINAL = "2020-12-30"
CUT = "2020-06-11"
STRESS = (100, 500, 1000)


def require(ok, why):
    if not ok:
        raise ValueError("STOP " + why)


def cases():
    return json.loads((HERE / "shared/close.json").read_bytes())


def factor(year, pair):
    """Отношение двух годовых множителей R133 с собственными начальными оценками"""
    a, b = (year["books"][i] for i in pair.split("-"))
    return Q(a["close"]) * Q(b["open"]) / (Q(a["open"]) * Q(b["close"]))


def targets(c, pair):
    out = {"ORDER": Q(1)}
    if c["id"] == FINAL:
        y = c["history"]["2020"]
        require(y["start"] == START and y["end"] == "2020-12-31", "год на долях")
        out.update(SCALE=Q(201, 200), YEAR=factor(y, pair))
    return out


def linear(c, pair, q=Q(1)):
    """Постоянная часть и подписанные изменения в миллионных долях USD"""
    left, right = (c["books"][i] for i in pair.split("-"))

    def pos(book, sec):
        return book["shares"].get(sec, 0) * c["prices"][sec]

    return (
        left["nav"] - q * right["nav"],
        {i: pos(left, i) - q * pos(right, i) for i in c["prices"]},
    )
