"""Опора средних, процентилей и восстановимых линейных разностей"""

from itertools import combinations
from math import fsum

import numpy as np

from api import feed


MIN_MONTHS = 5
RANK_TOL = 1e-10


def support(vector):
    return int(np.count_nonzero(np.abs(vector) > feed.EPS))


def traces(values, indices, estimate):
    """Вес месяца в линейной границе, приведенный к общему знаменателю"""
    valid = np.asarray([value is not None for value in values])
    data = np.asarray([0.0 if value is None else value for value in values])
    denominators = valid[indices].sum(axis=1)
    means = data[indices].sum(axis=1) / denominators
    order = np.argsort(means, kind="stable")
    for p, label in ((0.025, "low"), (0.975, "high")):
        position = p * (len(order) - 1)
        i = int(position)
        fraction = position - i
        weights = np.zeros(len(data))
        for j, weight in ((i, 1 - fraction), (i + 1, fraction)):
            if weight:
                sample = order[j]
                counts = np.bincount(indices[sample], minlength=len(data))
                weights += counts * (weight / denominators[sample])
        vector = data * weights * len(data)
        if abs(fsum(vector) / len(data) - estimate[label]) > feed.EPS:
            raise ValueError("Сверка поддержки процентиля")
        yield vector


class _Basis:
    def __init__(self, size):
        self.rows = np.empty((0, size))

    def rest(self, vector):
        difference = vector - (self.rows @ vector) @ self.rows
        return difference - (self.rows @ difference) @ self.rows

    def add(self, vector):
        unused = self.rest(vector)
        size = np.linalg.norm(unused)
        if size > RANK_TOL:
            self.rows = np.vstack((self.rows, unused / size))


class Release:
    def __init__(self, size, neighboring=()):
        # У четырех месяцев остается как минимум четыре чистые группы из восьми
        half = MIN_MONTHS - 1
        groups = [np.arange(i, size, 2 * half) for i in range(2 * half)]
        self.scopes = tuple(np.concatenate(group) for group in combinations(groups, half))
        self.whole = _Basis(size)
        self.parts = tuple(_Basis(len(group)) for group in self.scopes)
        self.vectors = []
        self._record(np.ones(size))
        for vector in neighboring:
            if support(vector) >= MIN_MONTHS:
                self._record(np.asarray(vector))

    def _record(self, data):
        unit = data / np.max(np.abs(data))
        self.whole.add(unit)
        for basis, group in zip(self.parts, self.scopes, strict=True):
            basis.add(unit[group])
        self.vectors.append(data)

    def allow(self, vectors):
        """Пакет публикуется целиком, только когда проходят и его разности"""
        candidate = [np.asarray(vector) for vector in vectors]
        trial = Release(len(self.vectors[0]), self.vectors[1:])
        if not all(trial._allow_one(data) for data in candidate):
            return False
        for data in candidate:
            self._record(data)
        return True

    def _allow_one(self, data):
        if support(data) < MIN_MONTHS:
            return False
        for other in self.vectors:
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
