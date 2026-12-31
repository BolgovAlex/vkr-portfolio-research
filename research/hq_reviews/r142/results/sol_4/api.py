"""Подписанные вклады состава при общем ориентире"""

from fractions import Fraction
from math import fsum, isfinite

SIGNED = {
    "only_x": (0,),
    "only_y": (1,),
    "common": (2, 3),
    "more_x": (0, 2),
    "more_y": (1, 3),
}
PRESENCE = ("only_x", "only_y", "common")
DIRECTION = ("more_x", "more_y")


def _atoms(month, scale):
    """Положительные и отрицательные вклады четырех непересекающихся групп"""
    buckets = [[[], []] for _ in range(4)]
    for a, b, r in zip(month["a"], month["b"], month["r"], strict=True):
        if a == b:
            continue
        if a > b:
            group = 0 if b == 0 else 2
        else:
            group = 1 if a == 0 else 3
        value = scale * (b - a) * (r - month["m"])
        if not isfinite(value):
            raise ValueError("NONFINITE_SELECTION")
        buckets[group][int(value < 0)].append(value)
    # Точные суммы столбцов сохраняют тождества при проверке раскрытия
    return tuple(tuple(Fraction(fsum(leg)) for leg in group) for group in buckets)


def _series(case):
    monthly = {
        name: [] for name in (*SIGNED, *(g + "_abs" for g in PRESENCE), "total")
    }
    for month, scale in zip(case["months"], case["k"], strict=True):
        atoms = _atoms(month, scale)
        net = tuple(p + n for p, n in atoms)
        gross = tuple(p - n for p, n in atoms)
        for group, indices in SIGNED.items():
            monthly[group].append(sum(net[i] for i in indices))
        for group in PRESENCE:
            monthly[group + "_abs"].append(sum(gross[i] for i in SIGNED[group]))
        monthly["total"].append(sum(net))
    return {name: tuple(values) for name, values in monthly.items()}


def _signed(series):
    return {group: fsum(series[group]) for group in SIGNED}


def selection(case):
    """Вклады в долях единицы, без округления и раскрытия помесячных рядов"""
    return _signed(_series(case))
