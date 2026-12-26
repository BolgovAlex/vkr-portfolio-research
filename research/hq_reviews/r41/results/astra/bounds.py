"""Знак разности логарифмов через точное сравнение произведений"""
from dataclasses import dataclass
from fractions import Fraction as Q
from math import ceil, floor, prod

MICRO = Q(1, 10**6)
EPS = Q(1, 10**36)


def require(ok, label):
    if not ok:
        raise ValueError(f"STOP {label}")


def sign(value):
    return int(value > 0) - int(value < 0)


def fixed(q, places, rounding=None):
    """Десятичная запись с точным или направленным округлением"""
    scaled = q * 10**places
    if rounding is None:
        require(scaled.denominator == 1, "decimal precision")
        n = scaled.numerator
    else:
        n = rounding(scaled)
    whole, part = divmod(abs(n), 10**places)
    return (("-" if n < 0 else "") + f"{whole}.{part:0{places}d}").rstrip("0").rstrip(".")


@dataclass(frozen=True)
class Comparison:
    left: tuple
    right: tuple
    nav: Q

    def __post_init__(self):
        require(len(self.left) == len(self.right) > 0, "scenario count")
        require(min(self.left) > 0 and min(self.right) > 0 and self.nav > 0, "log domain")

    def gap(self, x, direction=0):
        # При x >= 0 наименьшее произведение слева дают минимальные множители и NAV
        d = direction * EPS
        require(x >= 0 and self.nav+d > 0 and min(self.right) > d, "domain")
        shift = d - x/(self.nav+d)
        require(min(self.left)+shift > 0, "log domain")
        return prod(g+shift for g in self.left) - prod(g-d for g in self.right)

    def bracket(self):
        start = sign(self.gap(Q(0)))
        if start < 0:
            return None
        if start == 0:
            return Q(0), Q(0)
        boundary = self.nav * min(self.left)
        unit = MICRO
        lo = 0
        while True:
            # hi сначала служит открытой границей, логарифм в ней не вычисляется
            hi = outside = ceil(boundary/unit)
            while hi-lo > 1:
                mid = (lo+hi)//2
                value = self.gap(mid*unit)
                if value == 0:
                    return mid*unit, mid*unit
                if value > 0:
                    lo = mid
                else:
                    hi = mid
            if hi < outside:
                return lo*unit, hi*unit
            # Нуль между последним узлом и открытой границей
            lo *= 10
            unit /= 10

    def witness(self, x):
        low, exact, high = (self.gap(x, d) for d in (-1, 0, 1))
        require(low <= exact <= high, "product enclosure")
        return dict(loss_usd=fixed(x, 12), sign=sign(exact),
                    min_sign=sign(low), max_sign=sign(high),
                    gap_lower=fixed(low, 44, floor), gap_upper=fixed(high, 44, ceil),
                    rounding="PASS" if sign(low) == sign(high) else "UNKNOWN")
