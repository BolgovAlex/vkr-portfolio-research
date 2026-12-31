"""Проверка опоры, в том числе у разностей с ранее доступными итогами"""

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
        difference = self.residual(vector)
        size = np.linalg.norm(difference)
        if size > RANK_TOL:
            self.rows = np.vstack((self.rows, difference / size))


class Release:
    def __init__(self, size, prior, *, eligible_indices=None):
        indices = range(size) if eligible_indices is None else eligible_indices
        self.groups = tuple(np.array_split(np.asarray(indices, dtype=int), MIN_MONTHS))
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

    def mean(self, vector, denominator, units):
        values = np.asarray(vector, dtype=float)
        if not denominator or np.count_nonzero(np.abs(values) > EPS) < MIN_MONTHS:
            return None
        maximum = np.max(np.abs(values))
        unit = values / maximum
        independent = np.linalg.norm(self.whole.residual(unit)) > RANK_TOL
        if independent:
            if any(np.linalg.norm(basis.residual(unit[group])) <= RANK_TOL
                   for basis, group in zip(self.parts, self.groups, strict=True)):
                return None
            self._reserve(unit)
            self.released.add(unit)
        elif np.max(np.abs(self.released.residual(unit))) * maximum > EPS / 100:
            # Почти точная комбинация закрытых опор тоже требует подавления
            return None
        return round(units * fsum(values) / denominator, 6)
