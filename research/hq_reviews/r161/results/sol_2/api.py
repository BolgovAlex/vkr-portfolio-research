"""Оценка готового компромисса C на общем календаре"""

from math import isfinite
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r161 import feed


CONTROLS = ("U", "XH")
BLOCKS = (6, 3, 12)


class UnknownClose(ValueError):
    """Отсутствует результат закрытия"""


def _differences(rows, control):
    values = []
    for row in rows:
        left, right = row["net"]["C"], row["net"][control]
        if left is None or right is None:
            raise UnknownClose("Нет оценки закрытия")
        if not (isfinite(left) and isfinite(right)):
            raise ValueError("Невалидный логарифм")
        values.append(left - right)
    return tuple(values)


def growth(rows):
    """Парные разности C минус U и C минус XH в натуральных логарифмах"""
    result = {}
    for control in CONTROLS:
        values = _differences(rows, control)
        changed = sum(
            any(abs(v - w) > feed.EPS for v, w in zip(row["p"]["C"], row["p"][control], strict=True))
            for row in rows
        )
        positive = sum(1 for value in values if value > feed.EPS)
        negative = sum(1 for value in values if value < -feed.EPS)
        result[control] = dict(
            changed=changed,
            signs=dict(positive=positive, negative=negative, zero=len(values) - positive - negative),
            intervals={str(block): feed.interval(values, block) for block in BLOCKS},
        )
    return result
