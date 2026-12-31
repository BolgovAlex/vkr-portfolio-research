"""Оборот на сохраненных концах и точная граница подвижного потолка"""

from fractions import Fraction
from itertools import accumulate
from math import fsum, isfinite


TOL = 1e-10
NAME = Fraction(1, 10)
STOCK = Fraction(4, 5)
ZERO = Fraction(0)
EPS = Fraction(1, 10_000_000_000)


def turnover(c, e, w):
    return fsum((e, *(abs(x - old) for x, old in zip(w, c, strict=True))))


def moving_minimum(c, e, stock, t):
    """Корень нижней границы допустимого оборота без поиска портфеля"""
    c = sorted(map(Fraction, c))
    e, stock, t = map(Fraction, (e, stock, t))
    n = len(c)
    old = e + sum(c, ZERO)
    if stock < 0 or t < 0 or 2 * n * NAME * t >= 1:
        raise ValueError("MOVING_DOMAIN")

    def root(eps):
        needed = old - stock
        for count, prefix in enumerate(accumulate(c, initial=ZERO)):
            capped = n - count
            intercept = old + stock - 2 * (prefix + capped * (NAME + eps))
            needed = max(needed, intercept / (1 - 2 * capped * NAME * t))
        return needed

    def feasible(needed, eps):
        wealth = 1 - t * needed
        return wealth > 0 and stock <= min(STOCK * wealth + eps, n * (NAME * wealth + eps))

    needed = root(ZERO)
    if feasible(needed, ZERO):
        return needed, False
    # F сохраняется и при машинном округлении исходной цели на границе лимита
    needed = root(EPS)
    if not feasible(needed, EPS):
        raise ValueError("MOVING_CAPACITY")
    return needed, True


def details(s):
    """Одна проверка общей геометрии, с признаком численного края"""
    c, e, y, z, t = (s[k] for k in ("c", "e", "y", "z", "t"))
    if (
        len(c) != len(y) or len(c) != len(z) or not 0 <= t <= 0.005
        or not all(isfinite(x) and x >= 0 for x in (*c, *y, *z, e))
        or fsum((*c, e)) > 1 + TOL
    ):
        raise ValueError("GEOMETRY_INPUT")
    full, floor = (turnover(c, e, w) for w in (z, y))
    stock = fsum(z)
    a_full = 1 - t * full
    u = float(NAME) * a_full
    if (
        abs(fsum(y) - stock) > TOL or stock > float(STOCK) * a_full + TOL
        or max((*z, *y), default=0.0) > u + TOL
    ):
        raise ValueError("FIXED_BOX")
    clipped = tuple(min(v, u) for v in c)
    excess = fsum(v - b for v, b in zip(c, clipped, strict=True))
    balance = abs(stock - fsum(clipped))
    positive = fsum(max(v - b, 0.0) for v, b in zip(z, clipped, strict=True))
    negative = fsum(max(b - v, 0.0) for v, b in zip(z, clipped, strict=True))
    optional = full - floor
    if (
        abs(floor - fsum((e, excess, balance))) > TOL
        or abs(optional - 2 * min(positive, negative)) > TOL
    ):
        raise ValueError("FIXED_MINIMUM")
    exact_stock = sum(map(Fraction, z), ZERO)
    minimum, numerical_edge = moving_minimum(c, e, exact_stock, t)
    necessary = float(minimum)
    if e - necessary > TOL or necessary - floor > TOL:
        raise ValueError("MOVING_MINIMUM")

    result = {
        "full_turn": full, "floor_turn": floor, "optional": optional,
        "unavoidable_lower": necessary, "unavoidable_upper": necessary,
    }
    return result, {
        "forced_exit": e, "clip_to_cap": excess, "stock_balance": balance,
        "conservative_gap": floor - necessary,
        "maximum_saving": full - necessary, "numerical_edge": numerical_edge,
    }


def geometry(s):
    """Публичный интерфейс штаба, принимает только текущий сигнал"""
    result, _ = details(s)
    return result
