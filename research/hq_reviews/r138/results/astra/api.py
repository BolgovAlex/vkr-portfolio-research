"""Сертификат потери вложения при недоступной выручке от продаж"""

from math import fsum, isfinite

from r138.feed import BUY, SELL, TOL


def _limits(t, w, overlap, funds):
    line = 0.1 * t
    return (
        0.8 * t,
        fsum(min(x, line) for x in w),
        funds + fsum(min(x, line) for x in overlap),
    )


def _prior(c, e, w):
    if len(c) != len(w) or not all(0 <= x <= 1 for x in (*c, *w, e)):
        raise ValueError("Нарушена область входных долей")
    q = fsum((*c, e))
    demand = fsum(max(y - x, 0.0) for x, y in zip(c, w, strict=True))
    a0 = 1 - BUY * demand - SELL * q
    if not (0 <= q <= 1 and 0 <= a0 <= 1):
        raise ValueError("Капитал или резерв вне диапазона")
    overlap = tuple(map(min, c, w))
    funds = (1 - q) / (1 + BUY)
    low = _limits(a0, w, overlap, funds)
    f0 = min(low)

    # Даже при капитале 1 из старых акций нельзя оставить больше r
    r = min(0.8, fsum(min(x, 0.1) for x in overlap))
    ceiling = 1 - SELL * (q - r) - BUY * max(f0 - r, 0.0)
    top = min(_limits(ceiling, w, overlap, funds))
    slopes = (0.8, *(0.1 * sum(x > 0.1 * a0 for x in v) for v in (w, overlap)))
    return max(0.0, top - f0), low, slopes, a0


def bound_before(c, e, w):
    """Граница только по входным долям и цели, без расчета retain"""
    return _prior(c, e, w)[0]


def certificate(s, name):
    """Обе оценки в долях входящего счета, без использования исхода"""
    bound, low, slopes, a0 = _prior(s["c"], s["e"], s["targets"][name])
    exact = s["plans"][name]["retain"]
    buys, sales = exact["B"], exact["S"]
    release = 1 - BUY * buys - SELL * sales - a0
    if not (isfinite(release) and min(buys, sales) >= 0 and release >= -TOL):
        raise ValueError("Расходы retain несовместимы с резервом")
    f0 = min(low)
    # Правые опорные прямые всех трех ограничений, включая одновременное касание
    tangent = min(
        (level - f0) + slope * max(0.0, release)
        for level, slope in zip(low, slopes, strict=True)
    )
    return {"bound": bound, "refined": min(bound, tangent)}
