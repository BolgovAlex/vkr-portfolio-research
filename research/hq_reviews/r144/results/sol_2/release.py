"""Проверка опоры публичных средних и их линейных комбинаций"""

from math import fsum

import numpy as np


MIN_MONTHS = 5
SUPPORT = 1e-10
RANK_TOL = 1e-9


class Release:
    def __init__(self, size):
        self.basis = np.ones((1, size))
        self.groups = tuple(slice(offset, None, MIN_MONTHS) for offset in range(MIN_MONTHS))

    def allow(self, series, *, identical=False):
        trial = self.basis
        for items in series:
            values = np.asarray(items, dtype=float)
            if identical and not np.any(values):
                continue
            if np.count_nonzero(np.abs(values) > SUPPORT) < MIN_MONTHS:
                return False
            scale = np.max(np.abs(values))
            unit = values / scale
            enlarged = np.vstack((trial, unit))
            if np.linalg.matrix_rank(enlarged, tol=RANK_TOL) == len(trial):
                weights = np.linalg.lstsq(trial.T, unit, rcond=RANK_TOL)[0]
                if np.max(np.abs(unit - weights @ trial)) * scale > SUPPORT / 100:
                    return False
                continue
            # В каждой из пяти непересекающихся групп должен остаться полный базис
            if any(np.linalg.matrix_rank(enlarged[:, group], tol=RANK_TOL) < len(enlarged)
                   for group in self.groups):
                return False
            trial = enlarged
        self.basis = trial
        return True

    def mean(self, values, units, *, identical=False):
        if self.allow((values,), identical=identical):
            return round(units * fsum(values) / len(values), 6)
        return None
