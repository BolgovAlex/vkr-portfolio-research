"""Опора средних, процентилей и восстановимых разностей"""

from itertools import combinations

import numpy as np

EPS = 1e-10


def mean_evidence(values):
    active = np.array([v is not None for v in values])
    return np.array([0.0 if v is None else v for v in values]) / active.sum()


def interval_evidence(values, indices):
    """Вклады календарных месяцев в линейные процентили feed.interval"""
    active = np.array([v is not None for v in values])
    x = np.array([0.0 if v is None else v for v in values])
    counts = active[indices].sum(axis=1)
    means = x[indices].sum(axis=1) / counts
    order = np.argsort(means, kind="stable")
    vectors = []
    for percentile in (0.025, 0.975):
        rank = (len(order) - 1) * percentile
        i = int(rank)
        right = rank - i
        first = order[i]
        weight = (1 - right) * np.bincount(indices[first], minlength=len(x)) / counts[first]
        if right:
            second = order[i + 1]
            weight += right * np.bincount(indices[second], minlength=len(x)) / counts[second]
        vectors.append(weight * x)
    return vectors


def supported(column):
    return int(np.count_nonzero(np.abs(column) > EPS)) >= 5


def stable_span(columns):
    matrix = np.asarray(columns, dtype=float).T
    norms = np.linalg.norm(matrix, axis=0)
    usable = norms > 0
    if not any(usable):
        return True
    basis, singular, _ = np.linalg.svd(matrix[:, usable] / norms[usable], full_matrices=False)
    basis = basis[:, singular > 1e-12]
    blocks = [basis[i::8] for i in range(8)]
    for chosen in combinations(blocks, 4):
        subset = np.vstack(chosen)
        if len(subset) < basis.shape[1] or np.linalg.svd(subset, compute_uv=False)[-1] <= 1e-9:
            return False
    return True


def safe_group(new, previous):
    n = len(new[0])
    for i, column in enumerate(new):
        for old in [*previous, *new[:i]]:
            difference = n * (column - old)
            if np.any(np.abs(difference) > 1e-14) and not supported(difference):
                return False
    return stable_span([*previous, *new])
