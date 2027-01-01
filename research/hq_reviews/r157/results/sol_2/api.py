"""Оценка готовых долей на следующих двенадцати закрытиях"""

from fractions import Fraction
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r157 import feed


COUNTERS = (
    "end_r", "start_r", "dd_r", "dd_s", "dd_d", "prevented", "fewer_end",
    "disjoint", "better", "worse", "equal",
)


def _exact(value):
    return type(value) is int or isinstance(value, Fraction)


def evaluate(rows, actual):
    """Точные счетчики событий, конечного капитала и непересекающихся окон"""
    totals = dict.fromkeys(COUNTERS, 0)
    previous = None
    next_free = None
    for row, path in zip(rows, actual, strict=True):
        t = row["t"]
        if type(t) is not int or (previous is not None and t <= previous):
            raise ValueError("Нарушен порядок годовых окон")
        previous = t
        if len(path) != feed.YEAR + 1 or not all(_exact(g) for g in path):
            raise ValueError("Требуются начальная оценка и двенадцать точных закрытий")
        z_r, z_s, z_d = (row[key] for key in ("z_r", "z_s", "z_d"))
        if not all(_exact(z) for z in (z_r, z_s, z_d)) or not 0 <= z_d <= z_s <= z_r <= 1:
            raise ValueError("Вложение долей")

        end, start, drawdown = feed.stresses(path)
        dd_r = z_r * drawdown > 1
        dd_s = z_s * drawdown > 1
        dd_d = z_d * drawdown > 1
        prevented = dd_r and not dd_d
        difference = (z_d - z_r) * (path[-1] - 1)
        flags = dict(
            end_r=z_r * end > 1, start_r=z_r * start > 1,
            dd_r=dd_r, dd_s=dd_s, dd_d=dd_d, prevented=prevented,
            fewer_end=prevented and difference < 0,
            better=difference > 0, worse=difference < 0, equal=difference == 0,
        )
        for key, flag in flags.items():
            totals[key] += flag

        if prevented and (next_free is None or t >= next_free):
            totals["disjoint"] += 1
            next_free = t + feed.YEAR

    if previous is None:
        raise ValueError("Нет годовых окон")
    return totals
