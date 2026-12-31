"""Проверка поддержки числовых хвостовых сравнений"""

import numpy as np


DISCLOSURE_TOL = 1e-12


def subtract(left, right):
    return tuple(a - b for a, b in zip(left, right, strict=True))


def support(values):
    return sum(v != 0 for v in values)


def small_difference(values):
    return any(values) and sum(abs(v) > DISCLOSURE_TOL for v in values) < 5


def enough_variation(values):
    """Малый остаток от постоянного уровня также требует скрытия"""
    ordered = np.sort(values)
    if np.count_nonzero(np.abs(ordered) > DISCLOSURE_TOL) < 5:
        return False
    cluster = np.searchsorted(ordered, ordered + 2 * DISCLOSURE_TOL, side="right") - np.arange(len(ordered))
    return len(ordered) - int(cluster.max()) >= 5


def common_patterns(stats, books):
    """Широко представленные столбцы должны порождать весь линейный набор"""
    n = len(stats[0].terms)
    zero = (0.0,) * n
    patterns = {}
    for book in books:
        columns = zip(*(s.coefficients.get(book, zero) for s in stats), strict=True)
        for i, pattern in enumerate(columns):
            if any(pattern):
                patterns.setdefault(pattern, set()).add(i)
    widespread = [p for p, dates in patterns.items() if len(dates) >= 5]
    return bool(widespread) and np.linalg.matrix_rank(widespread, tol=DISCLOSURE_TOL) == np.linalg.matrix_rank(
        list(patterns), tol=DISCLOSURE_TOL
    )


class Release:
    def __init__(self, books):
        self.books = books
        self.published = []

    def allow(self, item, comparisons=()):
        if not enough_variation(item.selected):
            return False
        weights = next(iter(item.coefficients.values()))
        for previous in self.published:
            if weights == next(iter(previous.coefficients.values())):
                delta = subtract(item.selected, previous.selected)
                if any(delta) and not enough_variation(delta):
                    return False
        known = [r.terms for r in self.published] + list(comparisons)
        if any(small_difference(subtract(item.terms, other))
               or small_difference(subtract(item.terms, tuple(-v for v in other))) for other in known):
            return False
        if not common_patterns([*self.published, item], self.books):
            return False
        self.published.append(item)
        return True
