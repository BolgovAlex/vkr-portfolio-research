"""Поддержка и защита разностей между общими оценками"""

import numpy as np


MIN_SUPPORT = 5
SUPPORT_TOL = 1e-10
SPAN_TOL = 1e-8


def support(row):
    return sum(abs(x) > SUPPORT_TOL for x in row)


def disclose(columns, known, related=()):
    """Проверить вклад и раскрытие малой суммы через уже открытые оценки"""
    data = np.asarray(tuple(columns.values()), dtype=float)
    public = np.asarray((np.ones(data.shape[1]), *known), dtype=float)
    candidates = np.concatenate((data, public))
    protected = []

    def protect(rows):
        for values in (rows, rows - np.median(rows, axis=1, keepdims=True)):
            count = np.count_nonzero(np.abs(values) > SUPPORT_TOL, axis=1)
            protected.extend(values[(count > 0) & (count < MIN_SUPPORT)])

    protect(data)
    if related:
        protect(np.asarray(related, dtype=float))
    for i, vector in enumerate(data):
        peers = candidates[i + 1:]
        protect(np.concatenate((peers - vector, peers + vector)))
    guards = np.asarray(protected, dtype=float).reshape(-1, data.shape[1])
    if len(guards):
        guards /= np.linalg.norm(guards, axis=1, keepdims=True)
    basis = np.empty((0, data.shape[1]))

    def add(vector, already_public):
        nonlocal basis, guards
        size = np.linalg.norm(vector)
        if size == 0:
            return True
        unit = vector / size
        for _ in range(2):
            unit -= (basis @ unit) @ basis
        residual = np.linalg.norm(unit)
        if residual <= SPAN_TOL:
            return already_public or not (0 < support(unit * size) < MIN_SUPPORT)
        unit /= residual
        rest = guards - (guards @ unit)[:, None] * unit
        exposed = np.linalg.norm(rest, axis=1) <= SPAN_TOL
        if not already_public and np.any(exposed):
            return False
        basis = np.vstack((basis, unit))
        guards = rest[~exposed]
        return True

    for vector in public:
        add(vector, True)
    return {key for key, vector in zip(columns, data, strict=True)
            if support(vector) >= MIN_SUPPORT and add(vector, False)}
