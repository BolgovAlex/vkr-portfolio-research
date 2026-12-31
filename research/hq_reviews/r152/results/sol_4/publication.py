"""Проверка опоры открытых сумм и восстановимых линейных разностей"""

from itertools import combinations
from math import isclose, sqrt

import numpy as np


EPS = 1e-10
RANK_EPS = 1e-12


def support(values):
    return int(np.count_nonzero(np.abs(values) > EPS))


def _basis(matrix):
    norms = np.linalg.norm(matrix, axis=0)
    active = norms > 0
    u, s, _ = np.linalg.svd(matrix[:, active] / norms[active], full_matrices=False)
    return u[:, s > RANK_EPS]


class Disclosure:
    def __init__(self, references, n):
        matrix = np.column_stack([np.ones(n), *references])
        parts = [np.arange(i, n, 8) for i in range(8)]
        groups = [np.concatenate(blocks) for blocks in combinations(parts, 4)]
        self.bases = [(ids, _basis(matrix[ids])) for ids in groups]

    def admit(self, arrays):
        # При исключении любых четырех дат остаются четыре полные группы
        bases = self.bases
        for array in arrays:
            if support(array) < 5:
                return False
            extended = []
            for ids, basis in bases:
                residual = array[ids] - basis @ (basis.T @ array[ids])
                residual -= basis @ (basis.T @ residual)
                norm = np.linalg.norm(residual)
                if norm <= EPS * sqrt(len(ids)):
                    return False
                extended.append((ids, np.column_stack([basis, residual / norm])))
            bases = extended
        self.bases = bases
        return True

    def protect(self, arrays):
        # Ориентиры общей сборки участвуют в проверке даже при зависимости
        for array in arrays:
            scale = np.linalg.norm(array)
            if not scale:
                continue
            array = array / scale
            extended = []
            for ids, basis in self.bases:
                residual = array[ids] - basis @ (basis.T @ array[ids])
                residual -= basis @ (basis.T @ residual)
                norm = np.linalg.norm(residual)
                if norm > RANK_EPS:
                    basis = np.column_stack([basis, residual / norm])
                extended.append((ids, basis))
            self.bases = extended


def percentile_vectors(values, indices, interval):
    """Вклады исходных месяцев в границы, в масштабе общего среднего"""
    n = len(values)
    draws = values[indices].sum(axis=1) / n
    order = np.argsort(draws, kind="stable")
    edges = []
    for p, key in ((0.025, "low"), (0.975, "high")):
        pos = (len(order) - 1) * p
        i = int(pos)
        fraction = pos - i
        counts = (1 - fraction) * np.bincount(indices[order[i]], minlength=n)
        if fraction:
            counts += fraction * np.bincount(indices[order[i + 1]], minlength=n)
        vector = values * counts
        if not isclose(float(vector.sum()) / n, interval[key], rel_tol=0.0, abs_tol=1e-14):
            raise ValueError("Граница и вклады месяцев расходятся")
        edges.append(vector)
    return edges
