"""Границы строгих превышений при непересекающихся полугодиях"""

import numpy as np
from scipy.optimize import linear_sum_assignment


HALF = 6


def _allowed(n, half=HALF):
    offset = np.arange(n)[:, None] - np.arange(n)
    return (offset <= 0) | (offset >= 2 * half)


def _violations(row):
    x, y = row["x"], row["y"]
    unit, den = row["unit"], row["den"]
    if (
        not x or len(x) != len(y)
        or type(unit) is not int or unit <= 0 or type(den) is not int or den != unit**2
        or any(type(v) is not int or v <= 0 for v in (*x, *y))
    ):
        raise ValueError("Шкала или маргинальная выборка")
    # Только индикаторы попадают в NumPy и решатель сопоставления
    threshold = 3 * den
    return np.array([[4 * a * b < threshold for b in y] for a in x], dtype=np.int8)


def _match(bad, allowed, *, maximize):
    cost = np.where(allowed, 1 - bad if maximize else bad, len(bad) + 1)
    left, right = linear_sum_assignment(cost)
    if len(left) != len(bad) or not np.all(allowed[left, right]):
        raise ValueError("Нет допустимого полного сопоставления")
    return int(bad[left, right].sum())


def disjoint(rows):
    """Минимум, максимум и хронологическая связь на каждом входном окне"""
    if not rows:
        raise ValueError("Нет окон")
    allowed = _allowed(len(rows[0]["x"]))
    low, high, ordered = [], [], []
    for row in rows:
        bad = _violations(row)
        if bad.shape != allowed.shape:
            raise ValueError("Изменился размер маргиналей")
        # Хронологическая связь с теми же маргиналями единственна
        diagonal = int(np.trace(bad))
        if diagonal != row["bad_adj"] or int(bad.sum()) != row["bad_ind"]:
            raise ValueError("Нарушена сверка исходных пар")
        lo = _match(bad, allowed, maximize=False)
        hi = _match(bad, allowed, maximize=True)
        if not 0 <= lo <= diagonal <= hi <= len(bad):
            raise ValueError("Противоречие границ")
        low.append(lo)
        high.append(hi)
        ordered.append(diagonal)
    return dict(low=tuple(low), high=tuple(high), ordered=tuple(ordered))
