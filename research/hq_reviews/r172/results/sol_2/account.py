"""Денежный вход, оценка и разложение для одной пары"""

from fractions import Fraction as Q
from math import fsum, isclose, log1p


ZERO = Q(0)
ONE = Q(1)
RATE = Q(1, 1000)
FIELDS = ("left_only", "right_only", "common", "total")


class MissingOutcome(ValueError):
    """Нет исхода по положительной позиции"""


def check_open(pair):
    left, right = pair["v"]
    amount, fee, cash = (pair[key] for key in ("amount", "fee", "cash"))
    if cash < ZERO or len(left) != len(right):
        raise ValueError("Касса и состав")
    for v in (left, right):
        stock = sum(v, ZERO)
        cap = cash + stock
        if (
            min(v, default=ZERO) < ZERO or stock != amount
            or fee != RATE * stock or cap + fee != ONE
            or 5 * stock > 4 * cap or 10 * max(v, default=ZERO) > cap
        ):
            raise ValueError("Баланс входа")


def close(pair, moves):
    """Применить изменения к готовым номиналам и вернуть множители и вклады"""
    left, right = pair["v"]
    g_left = g_right = pair["cash"]
    groups = dict.fromkeys(FIELDS[:3], ZERO)
    for a, b, r in zip(left, right, moves, strict=True):
        if not (a or b):
            continue
        if r is None:
            raise MissingOutcome("Исход занятой позиции")
        if r < -ONE:
            raise ValueError("Изменение ниже полной потери")
        g_left += a * (ONE + r)
        g_right += b * (ONE + r)
        group = "left_only" if not b else "right_only" if not a else "common"
        groups[group] += (a - b) * r

    diff = g_left - g_right
    if g_left <= ZERO or g_right <= ZERO or sum(groups.values(), ZERO) != diff:
        raise ValueError("Стоимость и разность")
    relative = float(diff / g_right)
    d = log1p(relative)
    # При равенстве множителей деленная разность логарифма равна 1/G
    slope = d / relative if relative else 1.0
    terms = {key: float(raw / g_right) * slope for key, raw in groups.items()}
    if not isclose(fsum(terms.values()), d, rel_tol=1e-12, abs_tol=1e-14):
        raise ValueError("Разложение логарифма")
    return (g_left, g_right), dict(terms, total=d)
