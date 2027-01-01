"""Точные массы круговых блоков на готовых парных приростах M03 R2"""

from bisect import bisect_left, bisect_right
from collections import Counter
from decimal import Decimal as D, localcontext
from fractions import Fraction as F
from itertools import accumulate, combinations_with_replacement
from math import factorial, prod

from r193 import feed


MONTHS = 24
LENGTHS = (3, 6, 12)
ANNUAL = F(201, 200)
UPPER = ANNUAL ** 2
LOWER = 1 / UPPER


def _factors(left, right):
    schedules, curves = [], []
    for book in (left, right):
        if not isinstance(book, dict):
            raise ValueError("STOP book")
        nav, signals = book.get("nav"), book.get("signals")
        if nav is None or signals is None:
            return None
        if not isinstance(nav, dict) or not isinstance(signals, list):
            raise ValueError("STOP fields")
        if len(signals) != MONTHS + 1 or not all(isinstance(s, dict) for s in signals):
            raise ValueError("STOP signals")
        if any(s.get("execution") is None for s in signals):
            return None
        periods = feed.intervals(book)
        if any(not isinstance(a, str) or not isinstance(b, str) or a >= b for a, b in periods):
            raise ValueError("STOP intervals")
        schedules.append(periods)
        curves.append(nav)

    if schedules[0] != schedules[1]:
        raise ValueError("STOP pairing")
    days = [schedules[0][0][0]] + [b for _, b in schedules[0]]
    if any(nav.get(day) is None for nav in curves for day in days):
        return None
    if tuple(curves[0]) != tuple(curves[1]):
        raise ValueError("STOP calendar")

    ratios = []
    for day in days:
        h, m = curves[0][day], curves[1][day]
        if any(not isinstance(v, D) or not v.is_finite() or v <= 0 for v in (h, m)):
            raise ValueError("STOP NAV")
        ratios.append(F(h) / F(m))
    return [b / a for a, b in zip(ratios, ratios[1:])]


def _counts(products, half):
    """Каждая половина представлена мультимножествами с числом упорядочений"""
    mass = Counter()
    permutations = factorial(half)
    for indices in combinations_with_replacement(range(len(products)), half):
        weight = permutations // prod(factorial(n) for n in Counter(indices).values())
        mass[prod(products[i] for i in indices)] += weight

    values = sorted(mass)
    prefix = list(accumulate((mass[x] for x in values), initial=0))
    total = len(products) ** (2 * half)
    if prefix[-1] ** 2 != total:
        raise ValueError("STOP mass")

    below = above = equal_low = equal_high = 0
    for x, weight in mass.items():
        low, high = LOWER / x, UPPER / x
        # Справа от нижнего порога и слева от верхнего, чтобы учесть равенство снаружи
        below += weight * prefix[bisect_right(values, low)]
        above += weight * (prefix[-1] - prefix[bisect_left(values, high)])
        equal_low += weight * mass[low]
        equal_high += weight * mass[high]
    return {
        "total": total,
        "below": below,
        "inside": total - below - above,
        "above": above,
        "outside": below + above,
        "equal_low": equal_low,
        "equal_high": equal_high,
        "all_inside": below + above == 0,
    }


def _monthly_bp(factor, length):
    value = (D(factor.numerator) / D(factor.denominator)).ln()
    return format(10000 * value / length, ".18f")


def _length(factors, length):
    products = [
        prod(factors[(i + j) % MONTHS] for j in range(length))
        for i in range(MONTHS)
    ]
    n = MONTHS // length
    counts = _counts(products, n // 2)
    lo, hi = min(products), max(products)
    low_start, high_start = products.index(lo), products.index(hi)
    if (LOWER < lo ** n and hi ** n < UPPER) != counts["all_inside"]:
        raise ValueError("STOP extrema")
    return {
        "low_bp": _monthly_bp(lo, length),
        "high_bp": _monthly_bp(hi, length),
        "low_start": low_start,
        "high_start": high_start,
        "low_starts": [low_start] * n,
        "high_starts": [high_start] * n,
        **counts,
        **{
            key + "_share": format(D(counts[key]) / counts["total"], ".18f")
            for key in ("below", "inside", "above", "outside")
        },
    }


def blocks(left, right):
    """H минус контроль от закрытия после первой операции до конца 24 интервалов"""
    factors = _factors(left, right)
    with localcontext() as ctx:
        ctx.prec = 80
        return {
            "status": "UNKNOWN" if factors is None else "PASS",
            "mean_bp": None if factors is None else _monthly_bp(prod(factors), MONTHS),
            "delta_bp": _monthly_bp(ANNUAL, 12),
            "lengths": {
                str(k): None if factors is None else _length(factors, k) for k in LENGTHS
            },
        }


def study():
    books = feed.books()
    return {name: blocks(books["H"], books[name]) for name in feed.CONTROLS}
