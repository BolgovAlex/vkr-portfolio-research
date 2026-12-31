"""Проверка календарной опоры открытых средних"""

from itertools import combinations
from math import fsum

import numpy as np


MIN_MONTHS = 5
EPS = 1e-10
RANK_TOL = 1e-9


class Basis:
    def __init__(self, size):
        self.rows = np.empty((0, size))

    def residual(self, vector):
        difference = vector - (self.rows @ vector) @ self.rows
        return difference - (self.rows @ difference) @ self.rows

    def add(self, vector):
        residual = self.residual(vector)
        size = np.linalg.norm(residual)
        if size > RANK_TOL:
            self.rows = np.vstack((self.rows, residual / size))


def supported(vector):
    return sum(abs(value) > EPS for value in vector) >= MIN_MONTHS


class Release:
    def __init__(self, size, prior, eligible_indices):
        # Любые четыре вклада помещаются в четыре из восьми блоков
        half = MIN_MONTHS - 1
        blocks = np.array_split(np.asarray(eligible_indices, dtype=int), 2 * half)
        self.groups = tuple(np.concatenate(kept) for kept in combinations(blocks, half))
        self.whole = Basis(size)
        self.parts = tuple(Basis(len(group)) for group in self.groups)
        self.released = Basis(size)
        for vector in prior:
            data = np.asarray(vector, dtype=float)
            maximum = np.max(np.abs(data))
            if maximum:
                self._reserve(data / maximum)

    def _reserve(self, vector):
        self.whole.add(vector)
        for basis, group in zip(self.parts, self.groups, strict=True):
            basis.add(vector[group])

    def allow(self, vector):
        if not supported(vector):
            return False
        data = np.asarray(vector, dtype=float)
        maximum = np.max(np.abs(data))
        unit = data / maximum
        independent = np.linalg.norm(self.whole.residual(unit)) > RANK_TOL
        if independent:
            if any(np.linalg.norm(basis.residual(unit[group])) <= RANK_TOL
                   for basis, group in zip(self.parts, self.groups, strict=True)):
                return False
            self._reserve(unit)
            self.released.add(unit)
        elif np.max(np.abs(self.released.residual(unit))) * maximum > EPS / 100:
            # Близкая к известной комбинация может раскрыть малый остаток
            return False
        return True

    def mean(self, vector, denominator, units):
        if not denominator or not self.allow(vector):
            return None
        return round(units * fsum(vector) / denominator, 6)
