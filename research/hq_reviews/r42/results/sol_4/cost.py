"""Точные границы разности потерь для одной бумаги и стороны"""

from dataclasses import dataclass


USD_SCALE = 1_000_000


def usd(units):
    sign = '-' if units < 0 else ''
    whole, fraction = divmod(abs(units), USD_SCALE)
    return f'{sign}{whole}.{fraction:06d}'


def loss(shares, depth, unit):
    return max(shares - depth, 0) * unit


def cap_depth(shares, unit, cap):
    return max(0, shares - cap // unit) if unit else 0


@dataclass(frozen=True)
class Extreme:
    delta: int
    left_depth: int
    right_depth: int


@dataclass(frozen=True)
class Bounds:
    common_min: Extreme
    common_max: Extreme
    independent_min: Extreme
    independent_max: Extreme
    first_both_depth: int


def pair_bounds(left_shares, right_shares, unit, left_cap, right_cap):
    """Вычислить границы в фиксированных денежных единицах и целые свидетели"""
    if any(type(x) is not int or x < 0 for x in (left_shares, right_shares, unit, left_cap, right_cap)):
        raise ValueError('quantities, loss and caps must be nonnegative integers')
    # Между переломами потери линейны, после двух переломов обе равны нулю
    corners = [Extreme(loss(left_shares, d, unit) - loss(right_shares, d, unit), d, d)
               for d in sorted({0, left_shares, right_shares})]
    common_min = min(corners, key=lambda x: (x.delta, x.left_depth))
    common_max = min(corners, key=lambda x: (-x.delta, x.left_depth))
    # Каждая книга имеет собственный интервал потери от нуля до q * unit
    independent_min = Extreme(-right_shares * unit, left_shares, 0)
    independent_max = Extreme(left_shares * unit, 0, right_shares)
    first_both = max(cap_depth(left_shares, unit, left_cap), cap_depth(right_shares, unit, right_cap))
    return Bounds(common_min, common_max, independent_min, independent_max, first_both)
