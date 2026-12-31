"""Парный чистый эффект трех правил расходования одной суммы"""

from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r154 import feed


PAIRS = (("B", "H"), ("B", "U"), ("H", "U"))


def _pairs(rows):
    for left, right in PAIRS:
        effects = tuple(row["net"][left] - row["net"][right] for row in rows)
        changed = tuple(
            any(abs(a - b) > feed.EPS for a, b in zip(row["p"][left], row["p"][right], strict=True))
            for row in rows
        )
        yield left, right, effects, changed


def growth(rows):
    """Точные B_H, B_U и H_U с парным интервалом для блока 6"""
    result = {}
    for left, right, values, changed in _pairs(rows):
        interval = feed.interval(values, block=6)
        result[f"{left}_{right}"] = {
            **{k: interval[k] for k in ("mean", "low", "high")},
            "changed": sum(changed),
        }
    return result
