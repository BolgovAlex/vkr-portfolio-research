"""Точные доли оборота и условные границы для неизвестных месячных баз"""

from dataclasses import dataclass
from fractions import Fraction


LIMIT = Fraction(1, 4)
ERROR = Fraction(1, 10)
RANGE_END = 500


def ratio(numerator, denominator):
    return Fraction(numerator, denominator) if numerator is not None and denominator is not None else None


def add(left, right):
    return left + right if left is not None and right is not None else None


def subtract(left, right):
    return left - right if left is not None and right is not None else None


def full_sum(sequence):
    values = tuple(sequence)
    return sum(values, Fraction(0)) if None not in values else None


def test_limit(gap):
    if gap is None:
        return "UNKNOWN"
    return "PASS" if gap <= LIMIT else "FAIL"


@dataclass(frozen=True, slots=True)
class Bounds:
    proxy: Fraction | None
    low: Fraction | None
    high: Fraction | None

    def difference(self, other):
        return Bounds(
            subtract(self.proxy, other.proxy),
            subtract(self.low, other.high),
            subtract(self.high, other.low),
        )

    def shifted(self, shift):
        return Bounds(add(self.proxy, shift), add(self.low, shift), add(self.high, shift))

    @property
    def proxy_test(self):
        return test_limit(self.proxy)

    @property
    def range_test(self):
        if self.low is None or self.high is None:
            return "UNKNOWN"
        if self.high <= LIMIT:
            return "PASS_ALL"
        if self.low > LIMIT:
            return "FAIL_ALL"
        return "MIXED"


def monthly_bases(proxy, strict_status):
    if proxy is None or strict_status == "OK":
        return proxy, proxy
    return proxy * (1 - ERROR), proxy * (1 + ERROR)


def monthly_bounds(gross, proxy, strict_status):
    lower_base, upper_base = monthly_bases(proxy, strict_status)
    return Bounds(ratio(gross, proxy), ratio(gross, upper_base), ratio(gross, lower_base))


def combine(bounds):
    bounds = tuple(bounds)
    return Bounds(
        full_sum(b.proxy for b in bounds),
        full_sum(b.low for b in bounds),
        full_sum(b.high for b in bounds),
    )


@dataclass(frozen=True, slots=True)
class Curve:
    status: str
    b: Fraction | None
    affine_root: Fraction | None
    gap_at_zero: Fraction | None
    gap_at_500: Fraction | None
    slope: Fraction | None
    pass_from: Fraction | None
    pass_through: Fraction | None


def crossing(base, exit_gap, bp_scale=10_000):
    if base is None or exit_gap is None:
        return Curve("UNKNOWN", None, None, None, None, None, None, None)
    slope = -Fraction(exit_gap, bp_scale)
    start = base + exit_gap
    end = start + slope * RANGE_END
    if slope == 0:
        passing = (Fraction(0), Fraction(RANGE_END)) if start <= LIMIT else (None, None)
        return Curve("ALL" if start == LIMIT else "NONE", None, None, start, end, slope, *passing)
    root = Fraction(LIMIT - start, slope)
    inside = root if 0 <= root <= RANGE_END else None
    if start <= LIMIT and end <= LIMIT:
        passing = (Fraction(0), Fraction(RANGE_END))
    elif start > LIMIT and end > LIMIT:
        passing = (None, None)
    elif start <= LIMIT:
        passing = (Fraction(0), root)
    else:
        passing = (root, Fraction(RANGE_END))
    return Curve("ROOT" if inside is not None else "NONE", inside, root, start, end, slope, *passing)
