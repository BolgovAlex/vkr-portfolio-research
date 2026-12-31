"""Опора интервала и совместно публикуемых разностей"""

from itertools import combinations

import numpy as np

from api import feed


def interval_evidence(values):
    indices = feed.block_indices(len(values), 6)
    order = np.argsort(values[indices].sum(axis=1), kind="stable")
    vectors = []
    for percentile in (0.025, 0.975):
        rank = percentile * (len(order) - 1)
        left, fraction = int(rank), rank % 1
        weight = (1 - fraction) * np.bincount(indices[order[left]], minlength=len(values))
        if fraction:
            weight += fraction * np.bincount(indices[order[left + 1]], minlength=len(values))
        vectors.append(weight * values / len(values))
    return vectors


def supported(vector):
    return int(np.count_nonzero(np.abs(vector) > feed.EPS)) >= 5


def safe_group(new, previous):
    n = len(new[0])
    for i, column in enumerate(new):
        for old in [*previous, *new[:i]]:
            residual = n * (column - old)
            if np.any(np.abs(residual) > 1e-14) and not supported(residual):
                return False
    matrix = np.asarray([*previous, *new]).T
    norms = np.linalg.norm(matrix, axis=0)
    nonzero = norms > 0
    if not any(nonzero):
        return True
    basis, singular, _ = np.linalg.svd(matrix[:, nonzero] / norms[nonzero], full_matrices=False)
    basis = basis[:, singular > 1e-12]
    blocks = [basis[i::8] for i in range(8)]
    for selected in combinations(blocks, 4):
        subset = np.vstack(selected)
        if len(subset) < basis.shape[1] or np.linalg.svd(subset, compute_uv=False)[-1] <= 1e-9:
            return False
    return True
