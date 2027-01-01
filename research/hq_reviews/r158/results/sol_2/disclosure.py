"""Проверка опоры и восстановимых разностей только в памяти"""

from itertools import combinations
from math import fsum

import numpy as np

from api import feed


MIN_MONTHS = 5
RANK_TOL = 1e-10


def support(values):
    return int(np.count_nonzero(np.abs(values) > feed.EPS))


def traces(values, indices, estimate):
    """Привести две границы процентиля к вкладам исходного календаря"""
    means = values[indices].mean(axis=1)
    order = np.argsort(means, kind="stable")
    for p, label in ((0.025, "low"), (0.975, "high")):
        i, fraction = divmod(p * (len(order) - 1), 1)
        i = int(i)
        counts = (1 - fraction) * np.bincount(indices[order[i]], minlength=len(values))
        if fraction:
            counts += fraction * np.bincount(indices[order[i + 1]], minlength=len(values))
        vector = values * counts
        if abs(fsum(vector) / len(values) - estimate[label]) > feed.EPS:
            raise ValueError("Вклады месяцев в границу")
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
    def __init__(self, size, prior=()):
        # Любые четыре месяца оставляют чистыми хотя бы четыре группы из восьми
        half = MIN_MONTHS - 1
        groups = [np.arange(i, size, 2 * half) for i in range(2 * half)]
        self.scopes = tuple(np.concatenate(group) for group in combinations(groups, half))
        self.whole = _Basis(size)
        self.parts = tuple(_Basis(len(group)) for group in self.scopes)
        self.series = []
        self._record(np.ones(size))
        for vector in prior:
            data = np.asarray(vector)
            if support(data) >= MIN_MONTHS:
                self._record(data)

    def _record(self, data):
        unit = data / np.max(np.abs(data))
        self.whole.add(unit)
        for basis, group in zip(self.parts, self.scopes, strict=True):
            basis.add(unit[group])
        self.series.append(data)

    def allow(self, *vectors):
        """Среднее и обе границы выпускаются либо целиком, либо UNKNOWN"""
        trial = Release(len(self.series[0]), self.series[1:])
        if not all(trial._allow_one(data) for data in vectors):
            return False
        for data in vectors:
            self._record(data)
        return True

    def _allow_one(self, data):
        if support(data) < MIN_MONTHS:
            return False
        for other in self.series:
            if any(0 < support(vector) < MIN_MONTHS for vector in (data - other, data + other)):
                return False
        unit = data / np.max(np.abs(data))
        if np.linalg.norm(self.whole.rest(unit)) > RANK_TOL and any(
            np.linalg.norm(basis.rest(unit[group])) <= RANK_TOL
            for basis, group in zip(self.parts, self.scopes, strict=True)
        ):
            return False
        self._record(data)
        return True
