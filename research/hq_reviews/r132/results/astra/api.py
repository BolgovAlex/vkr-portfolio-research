"""Совместные ранги R131 с плоскими краями R132"""

import numpy as np

from r132 import feed
from r131.results.sol_2.api import align

LEVELS = (0.01, 0.05, 0.10, 0.25, 0.50, 0.75, 0.90, 0.95, 0.99)
TOL = 1e-10
GAP = 1e-7
CALLS = 705


def ranks(job):
    """У одинаковых значений один центр занимаемых интервалов вероятности"""
    values = np.asarray(job["history"], dtype=float)
    if (values.ndim != 2 or not values.size or not np.isfinite(values).all()
            or values.min() < -1):
        raise ValueError("HISTORY")
    u = np.empty_like(values)
    for col, v in enumerate(values.T):
        ordered = np.sort(v)
        lo = ordered.searchsorted(v, side="left")
        hi = ordered.searchsorted(v, side="right")
        u[:, col] = (lo + hi) / (2 * len(v))
    return u


def interpolate(u, nodes):
    """Вернуть матрицу месяц на выпуск, не меняя строки и исходные узлы"""
    q = np.asarray(nodes, dtype=float)
    if (q.shape != (u.shape[1], len(LEVELS)) or not np.isfinite(q).all()
            or not np.isfinite(u).all() or u.min() < 0 or u.max() > 1):
        raise ValueError("NODES")
    limited = np.clip(u, 0.05, 0.95)
    z = np.empty_like(limited, dtype=float)
    for col, v in enumerate(limited.T):
        z[:, col] = np.interp(v, LEVELS, np.sort(q[col]))
    if not np.isfinite(z).all():
        raise ValueError("NONFINITE")
    return np.maximum(-1.0, z)


def scenarios(job, nodes):
    return interpolate(ranks(job), nodes)


def matrices(job, nodes):
    if not job["ready"]:
        return {}, {}
    u = ranks(job)
    matrices_by_book, measures = {}, {}
    for book, knots in (("H", feed.historical(job)), ("B", nodes)):
        base = feed.scenarios(job, knots)
        changed = interpolate(u, knots)
        measures[book] = compare(u, base, changed)
        matrices_by_book[book] = changed
    matrices_by_book["M"] = matrices_by_book["H"]
    return matrices_by_book, measures


def _moments(matrix):
    centered = matrix - matrix.mean(axis=0)
    cov = centered.T @ centered / len(matrix)
    std = np.sqrt(np.diag(cov))
    std[np.ptp(matrix, axis=0) == 0] = 0.0
    pair = np.triu_indices(len(std), 1)
    return std, cov[pair], np.outer(std, std)[pair]


def compare(u, before, after):
    """Суммы с отдельными знаменателями для ячеек, столбцов, пар"""
    delta = after - before
    left, right = u < .05, u > .95
    if np.any(delta[left] < 0) or np.any(delta[right] > 0) or np.any(delta[~(left | right)]):
        raise ValueError("INTERPOLATION")
    s, c, d = _moments(before)
    t, b, e = _moments(after)
    valid = (d > 0) & (e > 0)
    corr0, corr1 = c[valid] / d[valid], b[valid] / e[valid]
    return dict(cells=u.size, low=int(left.sum()), high=int(right.sum()),
                up=int((delta > 0).sum()), down=int((delta < 0).sum()),
                value0=float(before.sum()), value1=float(after.sum()),
                absolute=float(np.abs(delta).sum()), columns=len(s),
                sd0=float(s.sum()), sd1=float(t.sum()), pairs=len(c),
                cov0=float(c.sum()), cov1=float(b.sum()),
                comparable=int(valid.sum()), rho0=float(corr0.sum()),
                rho1=float(corr1.sum()), abs_rho=float(np.abs(corr1 - corr0).sum()))


class Budget:
    def __init__(self):
        self.by_book = dict.fromkeys(("H", "B", "M"), 0)

    def use(self, book):
        if self.by_book[book] >= CALLS // 3:
            raise RuntimeError("CALL_LIMIT")
        self.by_book[book] += 1


def decide(job, book, positions, matrices_by_book, budget, solver):
    """Контрольные веса и исход следующего месяца сюда не поступают"""
    if not job["ready"]:
        return (), 0.0, 0
    c, e = align(job, positions)
    budget.use(book)
    result = solver(matrices_by_book[book], c, e, "MV" if book == "M" else "LOG")
    return result["x"], result["gap"], result["iterations"]
