"""Опора интервалов, сопоставимых сводок и восстановимых разностей"""

from itertools import combinations
from math import fsum

import numpy as np

from api import feed


MIN_MONTHS = 5
RANK_TOL = 1e-10


def support(values):
    return int(np.count_nonzero(np.abs(values) > feed.EPS))


def traces(repeats, indices, estimate):
    """Вес каждого исходного месяца в линейной границе процентиля"""
    order = np.argsort(repeats.mean(axis=1), kind="stable")
    for p, label in ((0.025, "low"), (0.975, "high")):
        i, fraction = divmod(p * (len(order) - 1), 1)
        i = int(i)
        vector = np.zeros(indices.shape[1])
        for j, weight in ((i, 1 - fraction), (i + 1, fraction)):
            if weight:
                sample = order[j]
                vector += weight * np.bincount(indices[sample], weights=repeats[sample], minlength=len(vector))
        if abs(fsum(vector) / len(vector) - estimate[label]) > feed.EPS:
            raise ValueError("Вклады месяцев в границу")
        yield vector


def fixed_repeats(rows, indices):
    """Исходные вклады для сверки границ официального пересчета"""
    d = np.array([row["d"] for row in rows], dtype=float)
    spent = d * np.array([row["alpha"] for row in rows])
    a = np.array([row["a"] for row in rows], dtype=float)
    move = np.array([row["b"] - row["a"] for row in rows])
    original = np.array([row["net"]["joint"] for row in rows])
    mass = d[indices].sum(axis=1)
    shares = np.divide(spent[indices].sum(axis=1), mass, out=np.full_like(mass, 0.5), where=mass > 0)
    return original[indices] - np.log(a[indices] + shares[:, None] * move[indices])


class OracleSupport:
    """Нижняя граница опоры без расчета долей при известных исходах"""

    def __init__(self, rows):
        self.fixed = np.array([row["net"]["fixed"] for row in rows])
        a = np.array([row["a"] for row in rows], dtype=float)
        b = np.array([row["b"] for row in rows])
        d = np.array([row["d"] for row in rows], dtype=float)
        self.ends = np.log(a), np.log(b)
        self.slope = np.divide(b - a, d, out=np.zeros_like(a), where=d > 0)
        self.a, self.move, self.d = a, b - a, d
        self.budget = fsum(row["d"] * row["alpha"] for row in rows)

    def enough(self, additions):
        return all(self.lower_bound(self.fixed + sign * additions) >= MIN_MONTHS for sign in (-1, 1))

    def lower_bound(self, targets):
        # Если логарифм совпадает с целью с точностью допуска, общий множитель
        # бюджетного равенства должен быть в соответствующем диапазоне
        lo, hi = targets - 2 * feed.EPS, targets + 2 * feed.EPS
        start, end = self.ends
        outside = (lo > np.maximum(start, end)) | (hi < np.minimum(start, end))
        forced = int(np.count_nonzero(outside))
        if forced >= MIN_MONTHS:
            return forced

        take = ~outside & (self.slope != 0)
        if not np.any(take):
            return forced
        left = self.slope[take] * np.exp(-lo[take])
        right = self.slope[take] * np.exp(-hi[take])
        low, high = np.minimum(left, right), np.maximum(left, right)
        low -= RANK_TOL * np.maximum(1, np.abs(low))
        high += RANK_TOL * np.maximum(1, np.abs(high))
        # При доле 1 возможен меньший множитель, при доле 0 больший
        low[(lo[take] <= end[take]) & (end[take] <= hi[take])] = -np.inf
        high[(lo[take] <= start[take]) & (start[take] <= hi[take])] = np.inf
        events = sorted([(x, -1) for x in low] + [(x, 1) for x in high])
        covered = maximum = 0
        for _, change in events:
            covered -= change
            maximum = max(maximum, covered)
        lower_bound = forced + len(low) - maximum
        if lower_bound < MIN_MONTHS and self._budget_forces_support(lo, hi, take):
            return MIN_MONTHS
        return lower_bound

    def _budget_forces_support(self, lo, hi, take):
        # Если совпадает все, кроме четырех месяцев, они могут дать не больше
        # четырех крупнейших послаблений каждой границы оставшегося бюджета
        a, move = self.a[take], self.move[take]
        left, right = (np.exp(lo[take]) - a) / move, (np.exp(hi[take]) - a) / move
        down = self.d[take] * np.clip(np.minimum(left, right), 0, 1)
        up = self.d[take] * (1 - np.clip(np.maximum(left, right), 0, 1))
        misses = MIN_MONTHS - 1
        minimum = fsum(down) - fsum(np.sort(down)[-misses:])
        maximum = fsum(self.d) - fsum(up) + fsum(np.sort(up)[-misses:])
        return self.budget < minimum - feed.EPS or self.budget > maximum + feed.EPS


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
    def __init__(self, size, prior=(), oracle=None):
        # Любые четыре месяца оставляют чистыми хотя бы четыре группы из восьми
        half = MIN_MONTHS - 1
        groups = [np.arange(i, size, 2 * half) for i in range(2 * half)]
        self.scopes = tuple(np.concatenate(group) for group in combinations(groups, half))
        self.whole = _Basis(size)
        self.parts = tuple(_Basis(len(group)) for group in self.scopes)
        self.series = []
        self.oracle = oracle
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
        trial = Release(len(self.series[0]), self.series[1:], self.oracle)
        if not all(trial._allow_one(data) for data in vectors):
            return False
        for data in vectors:
            self._record(data)
        return True

    def _allow_one(self, data):
        if support(data) < MIN_MONTHS or (self.oracle is not None and not self.oracle.enough(data)):
            return False
        for other in self.series[1:]:
            for vector in (data - other, data + other):
                n = support(vector)
                if 0 < n < MIN_MONTHS:
                    return False
                if n and self.oracle is not None and not self.oracle.enough(vector):
                    return False
        unit = data / np.max(np.abs(data))
        if np.linalg.norm(self.whole.rest(unit)) > RANK_TOL and any(
            np.linalg.norm(basis.rest(unit[group])) <= RANK_TOL
            for basis, group in zip(self.parts, self.scopes, strict=True)
        ):
            return False
        self._record(data)
        return True
