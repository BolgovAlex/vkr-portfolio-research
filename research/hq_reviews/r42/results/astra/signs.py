"""Две потери, точные границы произведений и максимальные интервалы"""
from fractions import Fraction as Q
from itertools import groupby
from math import prod

UNIT = 10**36
LABELS = ("POS", "NEG", "ZERO", "UNKNOWN")


def require(ok, label):
    if not ok:
        raise ValueError(f"STOP {label}")


def units(text):
    value = Q(text) * UNIT
    require(value.denominator == 1, "decimal grid")
    return value.numerator


class Product:
    """Все денежные величины и множители передаются в единицах 10⁻³⁶"""

    def __init__(self, values, nav, error=1):
        require(values and nav > error >= 0, "inputs")
        self.values = values
        self.nav = nav
        self.error = error
        self.cache = {}

    def at(self, loss):
        require(loss >= 0, "negative loss")
        if loss not in self.cache:
            self.cache[loss] = self._bounds(loss)
        return self.cache[loss]

    def _bounds(self, loss):
        bounds = []
        for d in (-self.error, self.error):
            v = self.nav + d
            numerators = [(g + d)*v - loss*UNIT for g in self.values]
            if min(numerators) <= 0:
                return None
            bounds.append(Q(prod(numerators), (UNIT*v)**len(numerators)))
        return tuple(bounds)


def compare(left, right):
    if left is None or right is None:
        return "UNKNOWN"
    if left[0] > right[1]:
        return "POS"
    if left[1] < right[0]:
        return "NEG"
    if left[0] == left[1] == right[0] == right[1]:
        return "ZERO"
    return "UNKNOWN"


def runs(key, labels):
    first = 0
    for label, sequence in groupby(labels):
        length = sum(1 for _ in sequence)
        yield dict(**key, first_depth=first, last_depth=first+length-1, sign=label)
        first += length


def reversal(old, new):
    # Отмечаем сохранение, даже если изменилось число глубин со сменой знака
    if "UNKNOWN" in old or "UNKNOWN" in new:
        return "UNKNOWN"
    require(all(b != "NEG" or a == "NEG" for a, b in zip(old, new, strict=True)), "right loss")
    if "NEG" not in old:
        return "NO_REVERSAL"
    return "PERSISTS" if "NEG" in new else "DISAPPEARS"
