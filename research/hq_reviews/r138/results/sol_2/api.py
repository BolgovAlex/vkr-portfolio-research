"""Оценка одного подготовленного пакета без переноса остатка"""

from math import fsum, isfinite, log1p


class Invalid(ValueError):
    """Публичный код причины остановки"""


def outcome(s, actual, name, method):
    plan = s["plans"][name][method]
    weights = plan["v"]
    if len(actual) != len(weights):
        raise Invalid("OUTCOME_WIDTH")
    held = [(v, r) for v, r in zip(weights, actual, strict=True) if v > 0]
    if any(not isfinite(r) or r < -1 for _, r in held if r is not None):
        raise Invalid("OUTCOME_VALUE")
    if any(r is None for _, r in held):
        return dict(multiplier=None, growth=None)
    if not isfinite(plan["A"]):
        raise Invalid("CAPITAL_VALUE")
    change = fsum((plan["A"] - 1, *(v * r for v, r in held)))
    if change <= -1:
        raise Invalid("NONPOSITIVE_MULTIPLIER")
    return dict(multiplier=1 + change, growth=log1p(change))
