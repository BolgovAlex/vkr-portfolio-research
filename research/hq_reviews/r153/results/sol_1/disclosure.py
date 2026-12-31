"""Контроль опоры совместно раскрываемых оценок"""

from itertools import combinations

import numpy as np

from api import feed


def supported(column):
    return int(np.count_nonzero(np.abs(column) > feed.EPS)) >= 5


def safe_group(additions, references):
    n = len(additions[0])
    for i, column in enumerate(additions):
        for old in [*references, *additions[:i]]:
            residual = n * (column - old)
            if np.any(np.abs(residual) > 1e-14) and not supported(residual):
                return False
    matrix = np.asarray([*references, *additions]).T
    norms = np.linalg.norm(matrix, axis=0)
    nonzero = norms > 0
    if not any(nonzero):
        return True
    basis, singular, _ = np.linalg.svd(matrix[:, nonzero] / norms[nonzero], full_matrices=False)
    basis = basis[:, singular > 1e-12]
    blocks = [basis[i::8] for i in range(8)]
    for chosen in combinations(blocks, 4):
        subset = np.vstack(chosen)
        if len(subset) < basis.shape[1] or np.linalg.svd(subset, compute_uv=False)[-1] <= 1e-9:
            return False
    return True
