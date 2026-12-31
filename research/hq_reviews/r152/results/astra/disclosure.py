"""Проверки поддержки в исходных единицах. Индивидуальные вклады остаются в памяти"""

from itertools import combinations, product
from math import fsum, isclose

import numpy as np
from r152 import feed


def supported(values):
    return sum(abs(x) > feed.EPS for x in values) >= 5


def signed_sums(vectors):
    """Все суммы и разности различных столбцов одной размерности"""
    data = np.asarray(vectors, dtype=float)
    for signs in product((-1, 0, 1), repeat=len(data)):
        if next((x for x in signs if x), 0) != 1:
            continue
        if not supported(np.array(signs) @ data):
            return False
    return True


def endpoints(values, block, interval):
    """Вклад по каждому месяцу с учетом нового знаменателя в каждом повторе"""
    valid = np.array([x is not None for x in values])
    x = np.array([0.0 if v is None else v for v in values], dtype=float)
    idx = feed.block_indices(len(values), block)
    count = valid[idx].sum(axis=1)
    feed.require(count.min() > 0, "Пустой повтор")
    order = np.argsort(x[idx].sum(axis=1) / count, kind="stable")
    parts = []
    for p, side in ((0.025, "low"), (0.975, "high")):
        pos = (len(order) - 1) * p
        i = int(pos)
        fraction = pos - i
        weights = np.zeros(len(values))
        for j, mass in ((i, 1 - fraction), (i + 1, fraction)):
            if mass:
                rep = order[j]
                weights += mass * np.bincount(idx[rep], minlength=len(x)) / count[rep]
        term = x * weights
        feed.require(isclose(fsum(term), interval[side], rel_tol=1e-11, abs_tol=1e-13),
                     "Линейный процентиль")
        parts.append(term)
    return parts


def intervals_safe(values, intervals):
    mean = np.array([v if v is not None else 0.0 for v in values]) / intervals[6]["n"]
    terms = [mean]
    for block, interval in intervals.items():
        if min(interval["support"]) < 5:
            return False
        low, high = endpoints(values, block, interval)
        terms.extend((low, high, high - low))
    return (all(supported(x) for x in terms)
            and all(supported(a - b) and supported(a + b) for a, b in combinations(terms, 2)))


def calibration_safe(h, b, observed):
    if not signed_sums((h, b, observed)):
        return False
    if fsum(observed) <= 0:
        return False
    # Отношения сумм, отличие от единицы, разности и обратные отношения
    quotients = []
    for x, y in ((observed, h), (observed, b), (h, observed), (b, observed), (h, b), (b, h)):
        quotients.append(np.asarray(x) / (fsum(y) / len(y)))
    return all(supported(x - y) for x, y in combinations(quotients, 2))
