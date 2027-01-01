"""Парный чистый рост и смена знака после расходов"""

from math import fsum, isfinite
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r158 import feed


BLOCKS = (6, 3, 12)


class UnknownClose(ValueError):
    """Отсутствует оценка положительной позиции"""


def _marks(row):
    points = {}
    for rule in feed.RULES:
        point = feed.mark(feed.package(row, rule), row["actual"])
        stated = row["net"][rule]
        if point["growth"] is None or stated is None:
            raise UnknownClose("Нет оценки положительной позиции")
        if not isfinite(stated) or abs(point["growth"] - stated) > feed.EPS:
            raise ValueError("Сверка чистого роста")
        points[rule] = point
    if not row["ready"] and any(points[rule] != points["joint"] for rule in feed.CONTROLS):
        raise ValueError("Разные общие выходы")
    return points


def _price_counts(points, control):
    lost = saved = 0
    eps = feed.EPS
    for row in points:
        joint, other = row["joint"], row[control]
        net = joint["multiplier"] - other["multiplier"]
        price = fsum((net, joint["fee"], -other["fee"]))
        lost += price > eps and net <= eps
        saved += price < -eps and net >= -eps
    return dict(lost=lost, saved=saved)


def _values(rows):
    return {control: tuple(row["net"]["joint"] - row["net"][control] for row in rows)
            for control in feed.CONTROLS}


def growth(rows):
    """Интервалы по полному календарю и счетчики смены знака"""
    points = tuple(map(_marks, rows))
    values = _values(rows)
    return dict(
        effects={control: {str(block): feed.interval(values[control], block) for block in BLOCKS}
                 for control in feed.CONTROLS},
        price={control: _price_counts(points, control) for control in feed.CONTROLS},
    )
