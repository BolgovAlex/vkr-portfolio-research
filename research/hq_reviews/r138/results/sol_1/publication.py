"""Подавление малых вкладов и их раскрывающих разностей"""

from math import fsum

import numpy as np


MIN_SUPPORT = 5
RANK_TOL = 1e-10


def rare(rows, ready, tol):
    """Проверить вклад и отклонения от постоянного уровня на общей базе"""
    def small(values):
        counts = np.count_nonzero(np.abs(values) > tol, axis=1)
        return values[(counts > 0) & (counts < MIN_SUPPORT)]

    yield from small(rows)
    yield from small(rows - np.median(rows, axis=1, keepdims=True))
    if np.any(ready) and np.any(~ready):
        centered = rows.copy()
        for mask in (ready, ~ready):
            centered[:, mask] -= np.median(rows[:, mask], axis=1, keepdims=True)
        yield from small(centered)


def disclose(columns, ready, tol, *, known=(), related=()):
    """Средние на одной базе, пока ими нельзя восстановить защищенную сумму"""
    ready = np.asarray(ready, dtype=bool)
    data = np.asarray(tuple(columns.values()), dtype=float)
    public = np.asarray((np.ones(len(ready)), ready, *known), dtype=float)
    vectors = np.concatenate((data, public))
    protected = list(rare(np.asarray((*data, *related)), ready, tol))
    for i, vector in enumerate(vectors[:len(data)]):
        peers = vectors[i + 1:]
        protected.extend(rare(np.concatenate((peers - vector, peers + vector)), ready, tol))
    guards = np.asarray(protected, dtype=float).reshape(-1, len(ready))
    if len(guards):
        guards /= np.linalg.norm(guards, axis=1, keepdims=True)
    basis = np.empty((0, len(ready)))

    def add(vector, already_public):
        nonlocal basis, guards
        scale = np.linalg.norm(vector)
        if scale == 0:
            return True
        unit = vector / scale
        for _ in range(2):
            unit -= (basis @ unit) @ basis
        size = np.linalg.norm(unit)
        if size <= RANK_TOL:
            return True
        unit /= size
        after = guards - (guards @ unit)[:, None] * unit
        redundant = np.linalg.norm(after, axis=1) <= RANK_TOL
        if not already_public and np.any(redundant):
            return False
        basis = np.vstack((basis, unit))
        guards = after[~redundant]
        return True

    for vector in public:
        add(vector, True)

    amounts = {}
    for key, vector in zip(columns, data, strict=True):
        count = np.count_nonzero(np.abs(vector) > tol)
        if count >= MIN_SUPPORT and add(vector, False):
            amounts[key] = fsum(vector) / len(ready)
        else:
            amounts[key] = None if np.any(vector) else 0.0
    return amounts
