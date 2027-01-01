"""Проверка опоры открытых чисел в координатах месячных логарифмов"""

from itertools import combinations
from math import log

import numpy as np

from api import METRICS, MODES, drawdown, feed, interval

MIN_MONTHS = 5
ROUNDOFF = 1e-13


def _rare(vector):
    return (np.any(vector)
            and np.count_nonzero(np.abs(vector) > feed.EPS) < MIN_MONTHS)


class Support:
    """Проверка также вычитаний нескольких известных или уже открытых оценок"""

    def __init__(self, size):
        groups = np.arange(size) % 8
        self.keep = [np.ones(size, dtype=bool)] + [
            ~np.isin(groups, erased) for erased in combinations(range(8), MIN_MONTHS - 1)
        ]
        self.basis = [np.empty((mask.sum(), 0)) for mask in self.keep]
        self.known = []

    def _residuals(self, vector):
        for mask, basis in zip(self.keep, self.basis, strict=True):
            residual = vector[mask]
            for _ in range(2):
                residual = residual - basis @ (basis.T @ residual)
            yield residual, np.linalg.norm(residual)

    def _insert(self, vector, residuals):
        self.known.append(vector)
        for i, (residual, norm) in enumerate(residuals):
            if norm > ROUNDOFF:
                self.basis[i] = np.column_stack((self.basis[i], residual / norm))

    def anchor(self, vector):
        vector = np.array(vector, dtype=float)
        self._insert(vector, tuple(self._residuals(vector)))

    def admit(self, vector):
        vector = np.array(vector, dtype=float)
        if _rare(vector) or any(
            _rare(vector - other) or _rare(vector + other) for other in self.known
        ):
            return False
        residuals = tuple(self._residuals(vector))
        if residuals[0][1] > ROUNDOFF and any(
            norm <= feed.EPS * np.sqrt(len(residual))
            for residual, norm in residuals[1:]
        ):
            return False
        self._insert(vector, residuals)
        return True


def _r132(rows, guard):
    # Те же доли и горизонт R132, включая нулевые расходы и постоянный сдвиг
    every = tuple(range(len(rows)))
    for book in feed.BOOKS:
        no_cost = tuple(log(row["books"][book]["G"]) for row in rows)
        fixed = (feed.logs(rows, book, 3, s, every) for s in (0, 1, 5, 10, 25, 50, 100))
        for logs in (no_cost, *fixed):
            guard.anchor(logs)
            _, start, end = drawdown(logs)
            guard.anchor(interval(logs, start, end))


def mask_linked_nav(result):
    """Закрыть денежные уровни, связанные опубликованными поправками и отношениями"""
    books = result["10/10"]
    if any(values["nav_base"] is None for values in books.values()):
        for values in books.values():
            values["nav_low"] = None


def public_result(rows, raw, traces):
    guard = Support(len(rows))
    _r132(rows, guard)
    for tables in traces.values():
        for pair in feed.PAIRS:
            left, right = pair
            guard.anchor(np.subtract(tables[left]["nav_base"], tables[right]["nav_base"]))
        guard.anchor(np.subtract(tables["H"]["nav_low"], tables["M"]["nav_low"]))
    result = {
        f"{f}/{s}": {book: dict.fromkeys(METRICS) for book in feed.BOOKS}
        for f, s in MODES
    }
    # Сначала исходный и общий пути, затем индивидуальные границы
    for metric in METRICS:
        for mode, books in result.items():
            for book in ("H", "M", "B", "E"):
                if guard.admit(traces[mode][book][metric]):
                    books[book][metric] = raw[mode][book][metric]
    mask_linked_nav(result)
    return result
