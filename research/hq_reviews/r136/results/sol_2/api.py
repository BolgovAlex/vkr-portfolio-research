"""Стоимость одного зафиксированного пакета в долях входящего счета"""

from math import fsum, isfinite, log1p

from r136 import feed


class Invalid(ValueError):
    """Код причины, пригодный для публикации без строки источника"""


def package(s, name):
    weights = s["weights"][name]
    c, e, t = s["c"], s["e"], s["t"]
    if len(c) != len(weights) or not all(isfinite(x) and x >= 0 for x in (*c, *weights, e, t)):
        raise Invalid("PACKAGE")
    turn = float(feed.turnover(c, e, weights))
    fee = float(t * turn)
    capital = 1 - fee
    largest = max(weights, default=0.0)
    if capital <= 0 or fsum(weights) > 0.8 * capital + feed.TOL or largest > 0.1 * capital + feed.TOL:
        raise Invalid("LIMIT")
    return weights, turn, fee


def mark(plan, actual):
    weights, turn, fee = plan
    if len(weights) != len(actual):
        raise Invalid("OUTCOME_WIDTH")
    held = [(w, r) for w, r in zip(weights, actual, strict=True) if w > 0]
    if any(not isfinite(r) or r < -1 for _, r in held if r is not None):
        raise Invalid("OUTCOME_VALUE")
    if any(r is None for _, r in held):
        return dict(turnover=turn, fee=fee, multiplier=None, growth=None)
    change = fsum((-fee, *(w * r for w, r in held)))
    multiplier = 1 + change
    if multiplier <= 0:
        raise Invalid("MULTIPLIER")
    return dict(turnover=turn, fee=fee, multiplier=multiplier, growth=log1p(change))


def outcome(s, actual, name):
    return mark(package(s, name), actual)
