"""Потеря прогноза модуля попарной разности."""

from itertools import combinations
from math import fsum, isfinite


def _actual_spreads(values):
    realised = []
    for x, y in combinations(values, 2):
        realised.append(None if x is None or y is None else abs(x - y))
    return realised


def score(spreads, values):
    """Вернуть число известных пар, SSE, сумму прогнозов и сумму фактов."""
    if type(values) is not list or not 2 <= len(values) <= 16:
        raise ValueError("Ожидается список исходов для 2-16 выпусков")
    if any(v is not None and (type(v) is not float or not isfinite(v)) for v in values):
        raise ValueError("Исход должен быть конечным float или None")
    n = len(values)
    if type(spreads) is not list or len(spreads) != n * (n - 1) // 2:
        raise ValueError("Не хватает попарных прогнозов или есть лишние")
    if any(type(p) is not float or not isfinite(p) or p < 0 for p in spreads):
        raise ValueError("Прогноз должен быть конечным неотрицательным float")

    known = [(p, a) for p, a in zip(spreads, _actual_spreads(values), strict=True) if a is not None]
    errors = [(p - a) for p, a in known]
    try:
        sse = fsum(e * e for e in errors)
        predicted = fsum(p for p, _ in known)
        actual = fsum(a for _, a in known)
    except OverflowError as error:
        raise ValueError("Суммы выходят за диапазон float") from error
    if not all(map(isfinite, (sse, predicted, actual))):
        raise ValueError("Суммы выходят за диапазон float")
    return len(known), sse, predicted, actual
