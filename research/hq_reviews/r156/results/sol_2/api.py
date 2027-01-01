"""Последующая оценка заранее выбранных долей"""

from fractions import Fraction
from itertools import count
from math import fsum, log1p
from pathlib import Path
import sys
from typing import NamedTuple


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r156 import feed


YEAR = 12
EPS = Fraction(1, 10 ** 10)


class _Window(NamedTuple):
    t: int
    over_i: bool
    over_r: bool
    direction: int
    effect: float
    supported: bool


def _above_log_cutoff(relative):
    """Точное сравнение с exp(EPS) − 1 по рациональным границам"""
    term = lower = EPS
    for degree in count(1):
        if relative <= lower:
            return False
        term *= EPS / (degree + 1)
        # Отношение всех дальнейших членов не выше EPS / (degree + 2)
        upper = lower + term / (1 - EPS / (degree + 2))
        if relative >= upper:
            return True
        lower += term


def _positive_log(relative):
    try:
        return log1p(relative)
    except OverflowError:
        ratio = 1 + relative
        shift = ratio.numerator.bit_length() - ratio.denominator.bit_length()
        scaled = Fraction(ratio.numerator, ratio.denominator << shift)
        return shift * log1p(1) + log1p(scaled - 1)


def _windows(rows, actual):
    windows = []
    for row, loss in zip(rows, actual, strict=True):
        t, z_i, z_r = (row[key] for key in ("t", "z_i", "z_r"))
        if type(t) is not int or (windows and t <= windows[-1].t):
            raise ValueError("Нарушен порядок годовых окон")
        if not all(isinstance(value, (Fraction, int)) for value in (loss, z_i, z_r)):
            raise ValueError("Нет точного исхода или доли")
        if not (0 <= z_r <= z_i <= 1 and loss < 1):
            raise ValueError("Невалидная доля или годовой исход")

        loss_i, loss_r = Fraction(z_i) * loss, Fraction(z_r) * loss
        end_i, end_r = 1 - loss_i, 1 - loss_r
        direction = (end_r > end_i) - (end_r < end_i)
        relative = abs(end_r - end_i) / min(end_i, end_r)
        windows.append(_Window(
            t, loss_i > feed.LIMIT, loss_r > feed.LIMIT,
            direction, direction * _positive_log(relative), _above_log_cutoff(relative),
        ))
    if not windows:
        raise ValueError("Нет годовых окон")
    return windows


def _metrics(windows):
    support = 0
    next_free = windows[0].t
    for row in windows:
        if row.t >= next_free and row.supported:
            support += 1
            next_free = row.t + YEAR
    return dict(
        over_i=sum(row.over_i for row in windows),
        over_r=sum(row.over_r for row in windows),
        prevented=sum(row.over_i and not row.over_r for row in windows),
        better=sum(row.direction > 0 for row in windows),
        worse=sum(row.direction < 0 for row in windows),
        equal=sum(row.direction == 0 for row in windows),
        delta=fsum(row.effect for row in windows) / len(windows),
        support=support,
    )


def evaluate(rows, actual):
    """Счетчики, точная опора и средний логарифмический эффект для одной книги"""
    return _metrics(_windows(rows, actual))
