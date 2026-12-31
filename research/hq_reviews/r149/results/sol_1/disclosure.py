"""Совместная опора разрешенного среднего и прежних публикаций"""

from fractions import Fraction
from itertools import combinations

import numpy as np

EPS = Fraction("1e-10")


def supported(column):
    return sum(abs(value) > EPS for value in column) >= 5


def protected_span(columns):
    matrix = np.asarray(columns, dtype=float).T
    norms = np.linalg.norm(matrix, axis=0)
    nonzero = norms > 0
    if not any(nonzero):
        return True
    basis, singular, _ = np.linalg.svd(matrix[:, nonzero] / norms[nonzero], full_matrices=False)
    basis = basis[:, singular > 1e-12]
    blocks = [basis[i::8] for i in range(8)]
    for selected in combinations(blocks, 4):
        restriction = np.vstack(selected)
        if len(restriction) < basis.shape[1]:
            return False
        if np.linalg.svd(restriction, compute_uv=False)[-1] <= 1e-9:
            return False
    return True


def publishable(gap, recovered, references):
    # Из старого J−W и нового J−K получается K−W
    if not supported(gap) or (any(recovered) and not supported(recovered)):
        return False
    for reference in references:
        difference = tuple(a - b for a, b in zip(gap, reference, strict=True))
        if any(difference) and not supported(difference):
            return False
    return protected_span([*references, gap, recovered])
