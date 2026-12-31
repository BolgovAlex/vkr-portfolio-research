"""Проверка опоры открытых средних на общей сетке активных дат"""

from itertools import combinations
from math import sqrt

import numpy as np


EPS = 1e-10
RANK_EPS = 1e-9


def _span(matrix):
    norms = np.linalg.norm(matrix, axis=0)
    nonzero = norms > 0
    normalized = matrix[:, nonzero] / norms[nonzero]
    basis, singular, _ = np.linalg.svd(normalized, full_matrices=False)
    return basis[:, singular > RANK_EPS]


def supported_means(references, candidates, months):
    """Проверить вклад сверх константы, известных рядов и открываемых средних"""
    matrix = np.column_stack([np.ones(months), *references]).astype(float)
    parts = [np.arange(start, months, 8) for start in range(8)]
    subsets = [np.concatenate(keep) for keep in combinations(parts, 4)]
    bases = [(ids, _span(matrix[ids])) for ids in subsets]
    result = {}
    for key, values in candidates.items():
        if len(values) != months or any(value is None for value in values):
            result[key] = {"status": "UNKNOWN", "reason": "INCOMPLETE", "pp": None}
            continue

        vector = np.asarray(values, dtype=float)
        if np.count_nonzero(np.abs(vector) > EPS) < 5:
            result[key] = {"status": "UNKNOWN", "reason": "LOW_SUPPORT", "pp": None}
            continue

        augmented = []
        for ids, basis in bases:
            part = vector[ids]
            residual = part - basis @ (basis.T @ part)
            residual -= basis @ (basis.T @ residual)
            norm = np.linalg.norm(residual)
            if norm <= EPS * sqrt(len(ids)):
                break
            augmented.append((ids, np.column_stack([basis, residual / norm])))
        else:
            bases = augmented
            result[key] = {
                "status": "OK",
                "reason": "",
                "pp": f"{float(100 * sum(values) / months):+.6f}",
            }
            continue

        result[key] = {"status": "UNKNOWN", "reason": "DISCLOSURE", "pp": None}

    return result
