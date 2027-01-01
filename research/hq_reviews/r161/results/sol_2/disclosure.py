"""Опора интервалов и восстановимых разностей с выпуском R154"""

from itertools import combinations
from math import fsum

import numpy as np

from api import feed


MIN_MONTHS = 5
RANK_TOL = 1e-10


def support(values):
    return int(np.count_nonzero(np.abs(values) > feed.EPS))


def _rare(values):
    return 0 < support(values) < MIN_MONTHS


def traces(values, indices, estimate):
    """Вклады исходных месяцев в оба линейных процентиля"""
    order = np.argsort(values[indices].mean(axis=1), kind="stable")
    for probability, label in ((0.025, "low"), (0.975, "high")):
        i, fraction = divmod(probability * (len(order) - 1), 1)
        i = int(i)
        counts = (1 - fraction) * np.bincount(indices[order[i]], minlength=len(values))
        if fraction:
            counts += fraction * np.bincount(indices[order[i + 1]], minlength=len(values))
        vector = values * counts
        if abs(fsum(vector) / len(values) - estimate[label]) > feed.EPS:
            raise ValueError("Опора границы")
        yield vector


class _Basis:
    def __init__(self, size):
        self.rows = np.empty((0, size))

    def rest(self, vector):
        difference = vector - (self.rows @ vector) @ self.rows
        return difference - (self.rows @ difference) @ self.rows

    def add(self, vector):
        rest = self.rest(vector)
        length = np.linalg.norm(rest)
        if length > RANK_TOL:
            self.rows = np.vstack((self.rows, rest / length))


class Release:
    def __init__(self, size, prior=(), bridges=(), oracle=None):
        # Любые четыре месяца оставляют чистыми хотя бы четыре группы из восьми
        half = MIN_MONTHS - 1
        groups = [np.arange(i, size, 2 * half) for i in range(2 * half)]
        self.scopes = tuple(np.concatenate(group) for group in combinations(groups, half))
        self.whole = _Basis(size)
        self.parts = tuple(_Basis(len(group)) for group in self.scopes)
        self.prior = tuple(vector for vector in prior if support(vector) >= MIN_MONTHS)
        self.bridges = bridges
        self.oracle = oracle
        self.current = []
        self._record(np.ones(size))
        for vector in self.prior:
            self._record(vector)

    def _record(self, data):
        unit = data / np.max(np.abs(data))
        self.whole.add(unit)
        for basis, group in zip(self.parts, self.scopes, strict=True):
            basis.add(unit[group])

    def allow(self, *vectors):
        """Совместный выпуск обоснованного набора величин"""
        trial = Release(self.whole.rows.shape[1], self.prior, self.bridges, self.oracle)
        for vector in self.current:
            trial._record(vector)
            trial.current.append(vector)
        for data in vectors:
            if not trial._allow_one(data):
                return False
            trial._record(data)
            trial.current.append(data)
        self.whole, self.parts, self.current = trial.whole, trial.parts, trial.current
        return True

    def _allow_one(self, data):
        if support(data) < MIN_MONTHS or (self.oracle is not None and not self.oracle(data)):
            return False
        for other in (*self.prior, *self.current):
            if _rare(data - other) or _rare(data + other):
                return False
        for current in self.current:
            gap = data - current
            if any(_rare(gap - bridge) or _rare(gap + bridge) for bridge in self.bridges):
                return False

        unit = data / np.max(np.abs(data))
        return not (
            np.linalg.norm(self.whole.rest(unit)) > RANK_TOL
            and any(np.linalg.norm(basis.rest(unit[group])) <= RANK_TOL
                    for basis, group in zip(self.parts, self.scopes, strict=True))
        )
