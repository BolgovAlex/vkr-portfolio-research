"""Защита малой поддержки средних, границ и их разностей"""

import numpy as np


MIN_SUPPORT = 5
EPS = 1e-10
SPAN_TOL = 1e-8


def support(row):
    return int(np.count_nonzero(np.abs(row) > EPS))


def disclose(groups, ready):
    """Проверить отдельные оценки и публиковать границы интервала вместе"""
    ready = np.asarray(ready, dtype=bool)
    data = np.asarray(tuple(vector for group in groups.values() for vector in group), dtype=float)
    public = np.asarray((np.ones(len(ready)), ready), dtype=float)
    sources = np.concatenate((data, public))
    protected = []

    def protect(rows):
        def append_sparse(values):
            counts = np.count_nonzero(np.abs(values) > EPS, axis=1)
            protected.extend(values[(counts > 0) & (counts < MIN_SUPPORT)])
        append_sparse(rows)
        append_sparse(rows - np.median(rows, axis=1, keepdims=True))
        if np.any(ready) and np.any(~ready):
            centered = rows.copy()
            for mask in (ready, ~ready):
                centered[:, mask] -= np.median(rows[:, mask], axis=1, keepdims=True)
            append_sparse(centered)

    protect(data)
    for i, vector in enumerate(data):
        next_rows = sources[i + 1:]
        protect(np.concatenate((next_rows - vector, next_rows + vector)))
    guards = np.asarray(protected, dtype=float).reshape(-1, data.shape[1])
    if len(guards):
        guards /= np.linalg.norm(guards, axis=1, keepdims=True)

    def project(vector, basis, guards, known=False):
        size = np.linalg.norm(vector)
        if size == 0:
            return basis, guards
        unit = vector / size
        for _ in range(2):
            unit -= (basis @ unit) @ basis
        residual = np.linalg.norm(unit)
        if residual <= SPAN_TOL:
            return None if not known and 0 < support(unit * size) < MIN_SUPPORT else (basis, guards)
        unit /= residual
        rest = guards - (guards @ unit)[:, None] * unit
        exposed = np.linalg.norm(rest, axis=1) <= SPAN_TOL
        if not known and np.any(exposed):
            return None
        return np.vstack((basis, unit)), rest[~exposed]

    basis = np.empty((0, data.shape[1]))
    for vector in public:
        basis, guards = project(vector, basis, guards, known=True)

    visible = set()
    for key, group in groups.items():
        if any(support(row) < MIN_SUPPORT for row in group):
            continue
        allowed = (basis, guards)
        for row in group:
            allowed = project(row, *allowed)
            if allowed is None:
                break
        if allowed is not None:
            visible.add(key)
            basis, guards = allowed
    return visible
