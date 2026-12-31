"""Защита малой поддержки на календаре, общем для трех счетов"""

import numpy as np


MIN_SUPPORT = 5
EPS = 1e-10
SPAN_TOL = 1e-8


def support(row):
    return int(np.count_nonzero(np.abs(row) > EPS))


def disclose(columns, known, ready):
    """Учитывать прошлые уровни и возможность восстановить малый остаток"""
    ready = np.asarray(ready, dtype=bool)
    data = np.asarray(tuple(columns.values()), dtype=float)
    references = np.asarray((np.ones(len(ready)), ready, *known), dtype=float)
    candidates = np.concatenate((data, references))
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
        peers = candidates[i + 1:]
        protect(np.concatenate((peers - vector, peers + vector)))
    guards = np.asarray(protected, dtype=float).reshape(-1, data.shape[1])
    if len(guards):
        guards /= np.linalg.norm(guards, axis=1, keepdims=True)
    basis = np.empty((0, data.shape[1]))

    def add(vector, already_public):
        nonlocal basis, guards
        scale = np.linalg.norm(vector)
        if scale == 0:
            return True
        unit = vector / scale
        for _ in range(2):
            unit -= (basis @ unit) @ basis
        residual = np.linalg.norm(unit)
        if residual <= SPAN_TOL:
            return already_public or not (0 < support(unit * scale) < MIN_SUPPORT)
        unit /= residual
        reduced = guards - (guards @ unit)[:, None] * unit
        exposed = np.linalg.norm(reduced, axis=1) <= SPAN_TOL
        if not already_public and np.any(exposed):
            return False
        basis = np.vstack((basis, unit))
        guards = reduced[~exposed]
        return True

    for vector in references:
        add(vector, True)
    return {key for key, vector in zip(columns, data, strict=True)
            if support(vector) >= MIN_SUPPORT and add(vector, False)}
