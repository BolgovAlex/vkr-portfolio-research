"""Проверка просадки при трех правилах связи полугодий"""

from fractions import Fraction

import numpy as np

from r155.results.sol_4.api import _allowed, _match
from r157 import feed

MODES = ("any", "disjoint", "ordered")
KEYS = tuple(f"{mode}_{size}" for size in ("full", "r") for mode in MODES)


def _bad(draw, den, share):
    p, q = share.numerator, share.denominator
    threshold = q * den
    return np.array(
        [[p * value > threshold for value in line] for line in draw],
        dtype=np.int8,
    )


def _maxima(bad, unrestricted, disjoint):
    any_count = _match(bad, unrestricted, maximize=True)
    disjoint_count = _match(bad, disjoint, maximize=True)
    # При j >= i одинаковые маргинали оставляют только j == i
    ordered_count = int(np.trace(bad))
    if not 0 <= ordered_count <= disjoint_count <= any_count <= len(bad):
        raise ValueError("Нарушено вложение разрешенных связей")
    return any_count, disjoint_count, ordered_count


def overlap(rows):
    """Число дат с максимумом вероятности просадки строго выше 5%"""
    if not rows:
        raise ValueError("Нет дат для проверки")
    disjoint = _allowed(feed.N, feed.HALF)
    unrestricted = np.ones_like(disjoint)
    counts = dict.fromkeys(KEYS, 0)
    for row in rows:
        scale, z_r = row["scale"], row["z_r"]
        if type(scale) is not int or scale <= 0:
            raise ValueError("Шкала полугодий")
        if type(z_r) not in (int, Fraction) or not 0 <= z_r <= 1:
            raise ValueError("Доля R156")
        _, draw = feed.matrices(row["paths"], scale)
        den = scale**2
        for size, share in (("full", 1), ("r", z_r)):
            bad = _bad(draw, den, share)
            maxima = _maxima(bad, unrestricted, disjoint)
            breaches = tuple(20 * count > feed.N for count in maxima)
            if breaches[0] != (share > row["cap_d"]):
                raise ValueError("Полное назначение расходится с потолком просадки")
            for mode, breach in zip(MODES, breaches, strict=True):
                counts[f"{mode}_{size}"] += int(breach)
    return counts
