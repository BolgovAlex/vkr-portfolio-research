"""Exact cash-compatibility intervals for the accepted order rule"""

from dataclasses import dataclass
from fractions import Fraction as F
from math import ceil, floor


FEE = F(3, 10_000)
BAND = F(1, 20)
ZERO = F(0)


def require(ok, message):
    if not ok:
        raise ValueError(message)


@dataclass(frozen=True)
class Interval:
    """A closed lower endpoint and an open, possibly unbounded upper endpoint"""

    lower: F
    upper: F | None

    def includes(self, value):
        return self.lower <= value and (self.upper is None or value < self.upper)

    def label(self):
        return f"[{self.lower},{self.upper if self.upper is not None else 'inf'})"


def overlap(a, b):
    lower = max(a.lower, b.lower)
    upper = min((x for x in (a.upper, b.upper) if x is not None), default=None)
    return None if upper is not None and lower >= upper else Interval(lower, upper)


def cent_limit(quantity, mark):
    require(mark > 0, "A positive mark is required")
    if quantity > 0:
        return F(floor(100 * mark * (1 + BAND)), 100)
    if quantity < 0:
        return F(ceil(100 * mark * (1 - BAND)), 100)
    return None


def reserve(raw, marks):
    require(raw.keys() == marks.keys(), "Reserve support differs from marked coordinates")
    prices = {k: cent_limit(q, marks[k]) for k, q in raw.items() if q > 0}
    require(all(p > 0 for p in prices.values()), "Positive purchases require positive limit prices")
    return (1 + FEE) * sum((raw[k] * p for k, p in prices.items()), ZERO)


def compatible_cash(raw, sent, marks):
    """Infer cash bounds from the saved floors, with all sales kept outside the reserve"""
    require(raw.keys() == sent.keys() == marks.keys(), "Cash bounds require the same packet support")
    buys = []
    for key in raw:
        q, s = raw[key], sent[key]
        require(type(q) is int and type(s) is int, f"Absolute shares must be integral: {key}")
        if q <= 0:
            require(s == q, f"Cash scaling changed an exit, sale or zero: {key}")
        else:
            require(0 <= s <= q, f"Purchase is outside its raw lot count: {key}")
            buys.append((q, s))
    amount = reserve(raw, marks)
    if all(s == q for q, s in buys):
        return amount, Interval(amount, None)
    if any(s == q for q, s in buys):
        raise ValueError("A partially scaled packet also contains a complete positive purchase")
    lo = max(F(s, q) for q, s in buys)
    hi = min(F(s + 1, q) for q, s in buys)
    require(lo < hi <= 1, "The recorded purchases admit no common scale")
    bounds = Interval(lo * amount, hi * amount)
    require(reserve(sent, marks) <= bounds.lower, "Recorded purchases cost more than the compatible lower cash bound")
    return amount, bounds


def quantity_ranges(raw, amount, available):
    """All possible submitted counts as cash ranges over one compatible interval"""
    ranges = {}
    for key, q in raw.items():
        if q <= 0:
            lower = upper = q
        else:
            require(amount > 0, f"Nonpositive reservation for purchase: {key}")
            lower = min(q, floor(q * available.lower / amount))
            # The supremum of cash is excluded. If it lands on a share wall the wall itself is unreachable.
            upper = q if available.upper is None else min(q, ceil(q * available.upper / amount) - 1)
            require(0 <= lower <= upper <= q, f"Empty submitted-size interval: {key}")
        ranges[key] = (lower, upper)
    return ranges
