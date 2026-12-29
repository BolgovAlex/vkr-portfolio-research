"""Точная кассовая граница на сохраненных количествах"""

from bisect import bisect_left
from dataclasses import dataclass
from fractions import Fraction


MAX_BP = 200
BP_SCALE = 10_000
FEE_BP = 3
MICRO_PER_USD = 1_000_000
START_MICRO = 100_000 * MICRO_PER_USD
CONTROL_BP = (0, 1, 10, 25, 50, 100, 150, 200)


def coefficient(quantity):
    """Микро-USD дополнительного расхода на цент изменения цены"""
    return abs(quantity) * (BP_SCALE + FEE_BP if quantity > 0 else BP_SCALE - FEE_BP)


def adverse_cents(price_cents, bp, *, right=False):
    ratio = price_cents * Fraction(bp) / BP_SCALE
    numerator, denominator = ratio.numerator, ratio.denominator
    if right:
        return numerator // denominator + 1
    return (numerator + denominator - 1) // denominator


def event_grid(prices):
    """Точки, после которых хотя бы одна цена увеличивает добавку"""
    points = {Fraction(0)}
    for price in sorted(set(prices)):
        last_k = (MAX_BP * price - 1) // BP_SCALE
        points.update(Fraction(BP_SCALE * k, price) for k in range(1, last_k + 1))
    return sorted(points)


@dataclass(frozen=True)
class Prior:
    by_price: tuple
    confirmed: bool = True

    def expense(self, bp, *, right=False):
        bp = Fraction(bp)
        num, den = bp.numerator, BP_SCALE * bp.denominator
        if right:
            return sum(weight * (price * num // den + 1) for price, weight in self.by_price)
        return sum(weight * ((price * num + den - 1) // den) for price, weight in self.by_price)

    @property
    def slope(self):
        return Fraction(sum(price * weight for price, weight in self.by_price), BP_SCALE)

    def slope_expense(self, bp):
        return self.slope * bp


@dataclass(frozen=True)
class Limit:
    status: str
    bp: Fraction | None
    slack: int | Fraction | None
    right_slack: int | None = None

    @property
    def jump(self):
        return self.slack - self.right_slack if self.right_slack is not None else None


def cent_limit(prior, surplus, points):
    if surplus < 0:
        return Limit("EMPTY", None, None)
    if not prior.confirmed:
        return Limit("UNKNOWN", None, None)
    upper_slack = surplus - prior.expense(MAX_BP)
    if upper_slack >= 0:
        return Limit("FULL", Fraction(MAX_BP), upper_slack)
    position = bisect_left(
        points, True, key=lambda bp: prior.expense(bp, right=True) > surplus
    )
    bp = points[position]
    at = surplus - prior.expense(bp)
    right = surplus - prior.expense(bp, right=True)
    if not at >= 0 > right:
        raise ArithmeticError("Нарушена точность кассовой границы")
    return Limit("BOUND", bp, at, right)


def linear_limit(prior, surplus):
    if surplus < 0:
        return Limit("EMPTY", None, None)
    if not prior.confirmed:
        return Limit("UNKNOWN", None, None)
    slope = prior.slope
    end_slack = surplus - slope * MAX_BP
    if end_slack >= 0:
        return Limit("FULL", Fraction(MAX_BP), end_slack)
    return Limit("BOUND", surplus / slope, Fraction(0))
