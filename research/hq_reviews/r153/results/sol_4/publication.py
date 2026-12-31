"""Опора публикуемых средних и их совместных линейных разностей"""

from itertools import combinations
from math import sqrt

import numpy as np


EPS = 1e-10
RANK_EPS = 1e-12


def support(values):
    return int(np.count_nonzero(np.abs(values) > EPS))


def _basis(matrix):
    norms = np.linalg.norm(matrix, axis=0)
    nonzero = norms > 0
    left, values, _ = np.linalg.svd(matrix[:, nonzero] / norms[nonzero], full_matrices=False)
    return left[:, values > RANK_EPS]


class Disclosure:
    def __init__(self, references, n):
        self.references = [np.ones(n), *references]
        groups = [np.arange(i, n, 8) for i in range(8)]
        self.parts = [np.concatenate(part) for part in combinations(groups, 4)]
        self._refresh()

    def _refresh(self):
        matrix = np.column_stack(self.references)
        self.bases = [(ids, _basis(matrix[ids])) for ids in self.parts]

    def protect(self, *additional):
        self.references.extend(additional)
        self._refresh()

    def admit(self, series):
        # Любые четыре даты оставляют не менее четырех нетронутых групп
        if support(series) < 5:
            return False
        augmented = []
        for ids, basis in self.bases:
            residual = series[ids] - basis @ (basis.T @ series[ids])
            residual -= basis @ (basis.T @ residual)
            norm = np.linalg.norm(residual)
            if norm <= EPS * sqrt(len(ids)):
                return False
            augmented.append((ids, np.column_stack([basis, residual / norm])))
        self.references.append(series)
        self.bases = augmented
        return True
