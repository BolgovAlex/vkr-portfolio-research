"""Общий срез годовых итогов двух отдельных версий М04."""

import csv
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
INPUTS = (
    "research/hq_reviews/r19/results/astra/paths.csv",
    "research/hq_reviews/r77/results/astra/output/coverage.csv",
)
FILE = HERE / "shared" / "outcomes.csv"
BOOKS = ("H", "B", "M")
VERSIONS = ("R19", "R77")
CASH = Decimal(100000)
WEIGHTS = (Fraction(1, 9), Fraction(4, 9), Fraction(4, 9))


def parse(rows):
    data = {v: {b: [] for b in BOOKS} for v in VERSIONS}
    for r in rows:
        v, b = r["version"], r["book"]
        i = int(r["regime"])
        if (
            v not in data
            or b not in BOOKS
            or i not in range(3)
            or Fraction(r["weight"]) != WEIGHTS[i]
        ):
            raise ValueError("STOP key or weight")
        known = b != "M" and (v == "R19" or i == 2)
        if (
            r["status"] != ("PASS" if known else "UNKNOWN")
            or bool(r["nav_usd"]) != known
        ):
            raise ValueError("STOP status")
        nav = Decimal(r["nav_usd"]) if known else None
        if known and (not nav.is_finite() or nav <= 0):
            raise ValueError("STOP NAV")
        data[v][b].append(
            dict(
                version=v,
                book=b,
                regime=i,
                weight=WEIGHTS[i],
                status=r["status"],
                nav_usd=nav,
            )
        )
    for group in data.values():
        for rows in group.values():
            rows.sort(key=lambda r: r["regime"])
            if [r["regime"] for r in rows] != [0, 1, 2]:
                raise ValueError("STOP scenario coverage")
    return data


def books(version):
    if version not in VERSIONS:
        raise ValueError("STOP version")
    with FILE.open(encoding="utf-8", newline="") as src:
        return parse(csv.DictReader(src))[version]
