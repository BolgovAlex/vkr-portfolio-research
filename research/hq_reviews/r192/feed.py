"""Годовые итоги М04 и допустимые совместные вероятности."""

import csv
from decimal import Decimal
from fractions import Fraction as F
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
SOURCE = "research/mop_dynamic_policy/annual_replay/"
INPUTS = (SOURCE + "result.json", SOURCE + "execution_stress/result.json")
BOOKS = ("H", "B", "K")
ACCESS = ("published", "series_0", "series_1", "separated_0", "separated_1")
KEYS = tuple((i, j) for i in range(3) for j in ACCESS)
MARKET = (F(1, 9), F(4, 9), F(4, 9))
START = Decimal("100000")
AMOUNTS = ("nav", "fee", "receivable", "drawdown", "turnover")
COUNTS = ("submitted", "filled", "blocked", "outside")


def cells():
    data = [dict(regime=i, access=j) for i, j in KEYS]
    with (HERE / "shared" / "accounts.csv").open(newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            v = data[KEYS.index((int(r["regime"]), r["access"]))]
            b = r["book"]
            if b not in BOOKS or b in v:
                raise ValueError("STOP book")
            v[b] = {k: Decimal(r[k]) for k in AMOUNTS} | {k: int(r[k]) for k in COUNTS}
    if not all(set(BOOKS) <= set(row) for row in data):
        raise ValueError("STOP coverage")
    return data


def vertices():
    with (HERE / "shared" / "vertices.csv").open(newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        if next(reader) != [f"m{i}_{j}" for i, j in KEYS]:
            raise ValueError("STOP order")
        return [tuple(map(F, r)) for r in reader]


def benchmarks():
    """Два исходных закона независимости рынка и доступа."""
    return {
        name: tuple(p * q for p in MARKET for q in columns)
        for name, columns in (
            ("series", (F(1, 2), F(1, 4), F(1, 4), F(0), F(0))),
            ("separated", (F(1, 2), F(0), F(0), F(1, 4), F(1, 4))),
        )
    }


def mean(values, weights):
    """Точное среднее рациональных или конечных десятичных чисел."""
    return sum((F(v) * w for v, w in zip(values, weights, strict=True)), F(0))
