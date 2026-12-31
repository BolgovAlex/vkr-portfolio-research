"""Контроль раскрытия на той же сетке исходных месяцев до перевода единиц"""

from itertools import combinations, product
from math import fsum, isclose

import numpy as np
from r153 import feed


def supported(values):
    return int(np.count_nonzero(np.abs(values) > feed.EPS)) >= 5


def signed_sums(vectors):
    """Суммы и разности по различным исходным столбцам с учетом тождеств"""
    x = np.asarray(vectors, dtype=float)
    for signs in product((-1, 0, 1), repeat=len(x)):
        if next((v for v in signs if v), 0) != 1:
            continue
        if not supported(np.array(signs) @ x):
            return False
    return True


def components_safe(columns):
    # Потеря = уровень + остаток. Для каждого закона доступны и сумма, и ее части
    pairs = {(a + c, b + c) for a, b, c in product((-1, 0, 1), repeat=3)}
    basis = np.array([columns[key] for key in ("level_H", "jensen_H", "level_B", "jensen_B",
                                              "actual")])
    for h, b, actual in product(pairs, pairs, (-1, 0, 1)):
        coeff = (*h, *b, actual)
        if next((v for v in coeff if v), 0) < 1:
            continue
        if not supported(np.asarray(coeff) @ basis):
            return False
    return True


def endpoint_weights(values, block, interval):
    """Интерполяция рангов с разными активными знаменателями"""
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
        feed.require(isclose(fsum(x * weights), interval[side], rel_tol=1e-11, abs_tol=1e-18),
                     "Проверка процентиля")
        parts.append(weights[valid] * interval["n"])
    return parts


def intervals_safe(values, intervals, columns):
    x = np.array([v for v in values if v is not None])
    weights = [np.ones(len(x))]
    for block, interval in intervals.items():
        if min(interval["support"]) < 5:
            return False
        lo, hi = endpoint_weights(values, block, interval)
        weights.extend((lo, hi, hi - lo))
    # Разность границ может убрать месяцы, которые представлены в обеих выборках
    regular = [np.array(columns[k]) for k in ("sq_H", "sq_B", "var_H", "var_B")]
    for w in weights:
        if not supported(x * w) or not supported(x[w != 0]):
            return False
        for other in regular:
            if not (supported(x * w - other) and supported(x * w + other)):
                return False
    for a, b in combinations(weights, 2):
        for w in (a - b, a + b):
            if not supported(x * w) or not supported(x[w != 0]):
                return False
    return True
