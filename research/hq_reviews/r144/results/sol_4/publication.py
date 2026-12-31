"""Открытие средних при достаточной опоре оценок и остатков"""

from itertools import combinations_with_replacement
from math import fsum

from r144.feed import EPS

MIN_SUPPORT = 5


def delta(values, anchors):
    return tuple(x - y for x, y in zip(values, anchors, strict=True))


def _rare(values):
    count = 0
    for v in values:
        count += abs(v) > EPS
        if count >= MIN_SUPPORT:
            return False
    return count != 0


def _compatible(values, references):
    for ref in references:
        for sign in (-1, 1):
            if _rare(x + sign * y for x, y in zip(values, ref, strict=True)):
                return False
    for a, b in combinations_with_replacement(references, 2):
        for i, j in ((-1, -1), (-1, 1), (1, -1), (1, 1)):
            if _rare(fsum((x, i * y, j * z)) for x, y, z in zip(values, a, b, strict=True)):
                return False
    return True


class Publication:
    """Разрешенные суммы и изменения относительно известных нулевых ставок"""

    def __init__(self, anchors=()):
        self.levels = dict.fromkeys(anchors)
        self.changes = {}

    def mean(self, values, *, centered=None, structural_zero=False):
        support = sum(abs(v) > EPS for v in values)
        if structural_zero:
            if any(values):
                raise ValueError("STRUCTURAL_ZERO")
            return {"mean_bps": 0.0, "support_months": 0, "status": "STRUCTURAL_ZERO", "sign": 0}
        if support < MIN_SUPPORT:
            return {"mean_bps": None, "support_months": support, "status": "LOW_SUPPORT", "sign": None}
        if not _compatible(values, tuple(self.levels)) or (
            centered is not None
            and (_rare(centered) or not _compatible(centered, tuple(self.changes)))
        ):
            return {"mean_bps": None, "support_months": support, "status": "DIFFERENCE_WITHHELD", "sign": None}

        mean = fsum(values) / len(values)
        self.levels[values] = None
        if centered is not None and any(centered):
            self.changes[centered] = None
        return {
            "mean_bps": round(10_000 * mean, 6) or 0.0, "support_months": support,
            "status": "OK", "sign": (mean > 0) - (mean < 0),
        }
