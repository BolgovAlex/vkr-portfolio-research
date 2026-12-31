"""Месячный исход одного подготовленного пакета"""

from math import fsum, isfinite, log1p


class Invalid(ValueError):
    """Причина остановки без строки входа"""


def outcome(s, actual, name, mode, method):
    plan = s["plans"][name, mode][method]
    weights = plan["v"]
    if len(actual) != len(weights):
        raise Invalid("OUTCOME_WIDTH")
    held = [(v, r) for v, r in zip(weights, actual, strict=True) if v > 0]
    if any(not isfinite(r) or r < -1 for _, r in held if r is not None):
        raise Invalid("OUTCOME_VALUE")
    if any(r is None for _, r in held):
        return dict(multiplier=None, growth=None)
    cost = plan["A"] - 1
    change = fsum((cost, *(v * r for v, r in held)))
    if change <= -1:
        raise Invalid("NONPOSITIVE_MULTIPLIER")
    return dict(multiplier=1 + change, growth=log1p(change))
