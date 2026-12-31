"""Общий круговой блочный бутстреп и опора границ"""

from math import fsum

import numpy as np


SEED = 1729
DRAWS = 10_000
BLOCKS = (6, 3, 12)
PROBABILITIES = (0.025, 0.975)
TOL = 1e-10


def block_indices(size, block, draws=DRAWS):
    if min(size, block, draws) <= 0:
        raise ValueError("Нет календарной опоры")
    starts = np.random.default_rng(SEED).integers(0, size, size=(draws, (size + block - 1) // block))
    return ((starts[:, :, None] + np.arange(block)) % size).reshape(draws, -1)[:, :size]


def bounds(samples, indices, values):
    """Границы и суммы вкладов исходных месяцев при линейном квантиле"""
    interval = tuple(map(float, np.quantile(samples, PROBABILITIES, method="linear")))
    order = np.argsort(samples, kind="stable")
    evidence = []
    for p, bound in zip(PROBABILITIES, interval, strict=True):
        position = p * (len(order) - 1)
        rank = int(position)
        weight = position - rank
        counts = np.bincount(indices[order[rank]], minlength=len(values)) * (1 - weight)
        if weight:
            counts += weight * np.bincount(indices[order[rank + 1]], minlength=len(values))
        support = values * counts
        if abs(fsum(support) / indices.shape[1] - bound) > TOL:
            raise ValueError("Сверка опоры процентиля")
        evidence.append(support)
    return interval, evidence
