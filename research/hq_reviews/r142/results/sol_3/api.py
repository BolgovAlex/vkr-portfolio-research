"""Прямые комиссии и предел их возврата на фиксированных позициях"""

from itertools import accumulate
from math import fsum, isclose, isfinite
from operator import mul
from typing import NamedTuple


YEAR = 12


class Refund(NamedTuple):
    side: str
    gap: float
    windows: tuple[float, ...]
    months: tuple[float, ...]


def _fee_terms(case):
    x, y = [], []
    for coef, row in zip(case["k"], case["months"], strict=True):
        fx, fy = row["fx"], row["fy"]
        if not all(isfinite(v) and v >= 0.0 for v in (coef, fx, fy)):
            raise ValueError("FEE_INPUT")
        x.append(coef * fx)
        y.append(coef * fy)
    return tuple(x), tuple(y)


def _annual_weights(case):
    series = []
    for loss_key, weights_key in (("x", "wx"), ("y", "wy")):
        losses, weights = case[loss_key], case[weights_key]
        if (len(weights) != len(losses) or not weights
                or not all(isfinite(w) and w >= 0.0 for w in weights)
                or not isclose(fsum(weights), 1.0, rel_tol=0.0, abs_tol=1e-12)):
            raise ValueError("TAIL_INPUT")
        series.append(fsum(w * loss for w, loss in zip(weights, losses, strict=True)))
    return series[0] - series[1]


def _window_refund(g, f):
    # Замена множителей справа налево дает неотрицательные слагаемые
    before = tuple(accumulate(g, mul, initial=1.0))
    after = tuple(accumulate((a + b for a, b in zip(reversed(g), reversed(f), strict=True)),
                             mul, initial=1.0))[::-1]
    return tuple(fee * before[j] * after[j + 1] for j, fee in enumerate(f))


def _refund(case):
    gap = _annual_weights(case)
    side = "x" if gap >= 0.0 else "y"
    weights = case["w" + side]
    months = case["months"]
    g = tuple(row["g" + side] for row in months)
    f = tuple(row["f" + side] for row in months)
    if (len(g) - YEAR + 1 != len(weights)
            or not all(isfinite(x) and x > 0.0 and isfinite(x + fee) for x, fee in zip(g, f, strict=True))):
        raise ValueError("REFUND_INPUT")

    windows = []
    calendar_terms = [[] for _ in months]
    for i, weight in enumerate(weights):
        if weight == 0.0:
            windows.append(0.0)
            continue
        terms = _window_refund(g[i : i + YEAR], f[i : i + YEAR])
        windows.append(weight * fsum(terms))
        for j, value in enumerate(terms, i):
            calendar_terms[j].append(weight * value)
    return Refund(side, gap, tuple(windows), tuple(map(fsum, calendar_terms)))


def _account(case):
    x, y = _fee_terms(case)
    refund = _refund(case)
    candidate, control = fsum(x), fsum(y)
    result = dict(candidate=candidate, control=control, difference=candidate - control,
                  refund_bound=fsum(refund.windows))
    return result, x, y, refund


def charges(case):
    """Вклады f в ES и верхняя граница выигрыша от возврата комиссий"""
    result, _, _, _ = _account(case)
    return result
