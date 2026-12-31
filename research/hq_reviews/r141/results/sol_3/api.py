"""Лог-разность двух фиксированных счетов и вклад прямых комиссий"""

from math import fsum, isclose, isfinite, log, log1p
from typing import NamedTuple


YEAR = 12


class Effect(NamedTuple):
    net: float
    gross: float
    drag: float


def _log_ratio(numerator, denominator):
    relative = (numerator - denominator) / denominator
    if -0.5 <= relative <= 0.5:
        return log1p(relative)
    return log(numerator) - log(denominator)


def _cost(g, fee, restored):
    relative = fee / g
    return log1p(relative) if isfinite(relative) else log(restored) - log(g)


def _months(b, c):
    out = []
    for bg, bf, cg, cf in zip(b["g"], b["fee"], c["g"], c["fee"], strict=True):
        if not all(isfinite(x) for x in (bg, bf, cg, cf)) or min(bg, cg) <= 0 or min(bf, cf) < 0:
            raise ValueError("MONTH_INPUT")
        before_b, before_c = bg + bf, cg + cf
        if not isfinite(before_b) or not isfinite(before_c):
            raise ValueError("GROSS_MULTIPLIER")
        out.append(Effect(_log_ratio(bg, cg), _log_ratio(before_b, before_c),
                          _cost(bg, bf, before_b) - _cost(cg, cf, before_c)))
    if len(out) < YEAR:
        raise ValueError("WINDOW_LENGTH")
    return tuple(out)


def _windows(months):
    return tuple(Effect(*(fsum(column) for column in zip(*months[i : i + YEAR])))
                 for i in range(len(months) - YEAR + 1))


def _average(windows, weights):
    weights = tuple(weights)
    if (len(weights) != len(windows) or not all(isfinite(w) and w >= 0 for w in weights)
            or not isclose(fsum(weights), 1.0, rel_tol=0, abs_tol=1e-12)):
        raise ValueError("WINDOW_WEIGHTS")
    return Effect(*(fsum(x * w for x, w in zip(column, weights, strict=True))
                    for column in zip(*windows)))


def _costs_from_windows(windows, weights):
    net, gross, drag = _average(windows, weights)
    if not isclose(net, gross - drag, rel_tol=1e-12, abs_tol=1e-12):
        raise ValueError("LOG_IDENTITY")
    return dict(net=gross - drag, gross=gross, drag=drag)


def costs(b, c, w):
    """Взвешенные годовые лог-разности b − c на общих окнах"""
    return _costs_from_windows(_windows(_months(b, c)), w)
