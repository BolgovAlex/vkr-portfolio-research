"""Календарная опора оценок и восстанавливаемых разностей"""

from itertools import combinations
from math import fsum

import numpy as np


MIN_MONTHS = 5
EPS = 1e-10
RANK_TOL = 1e-9


def supported(values):
    return np.count_nonzero(np.abs(values) > EPS) >= MIN_MONTHS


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


class Release:
    def __init__(self, size, active, reserved=(), known=()):
        # Любые четыре вклада помещаются в четыре из восьми групп
        half = MIN_MONTHS - 1
        blocks = tuple(np.asarray(active, dtype=int)[i::(2 * half)] for i in range(2 * half))
        self.groups = tuple(np.concatenate(kept) for kept in combinations(blocks, half))
        self.whole = Basis(size)
        self.parts = tuple(Basis(len(group)) for group in self.groups)
        self.released = Basis(size)
        for series, public in ((reserved, False), (known, True)):
            for vector in series:
                data = np.asarray(vector, dtype=float)
                maximum = np.max(np.abs(data))
                if maximum:
                    unit = data / maximum
                    self._reserve(unit)
                    if public:
                        self.released.add(unit)

    def _reserve(self, vector):
        self.whole.add(vector)
        for basis, group in zip(self.parts, self.groups, strict=True):
            basis.add(vector[group])

    def allow(self, vector, origin=None):
        data = np.asarray(vector, dtype=float)
        where = np.abs(data) > EPS
        if origin is not None:
            where &= np.abs(origin) > EPS
        if np.count_nonzero(where) < MIN_MONTHS:
            return False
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
            return False
        return True

    def mean(self, vector):
        if not self.allow(vector):
            return None
        return round(10_000 * fsum(vector) / len(vector), 6)
