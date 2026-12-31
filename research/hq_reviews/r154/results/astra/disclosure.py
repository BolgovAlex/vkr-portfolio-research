"""Достаточная проверка опоры всех линейных сумм и разностей сводки"""

import numpy as np
from r154 import feed


def supported(matrix):
    """Каждая из пяти непересекающихся групп должна дать свой ненулевой вклад"""
    x = np.asarray(matrix, dtype=float)
    if x.ndim != 2 or x.shape[1] == 0 or not np.isfinite(x).all():
        return False
    for i in range(5):
        block = x[i::5]
        if len(block) < x.shape[1]:
            return False
        smallest = np.linalg.svd(block, compute_uv=False)[-1]
        if smallest <= 2 * feed.EPS * len(block) ** .5:
            return False
    return True


def safe_panel(panel):
    # Уровень = уровень U + линейный эффект − потеря, включая перекрестные оценки
    basis = []
    for entry in panel:
        row = []
        for law in feed.LAWS:
            row.append(entry[law]["U"]["level"])
            for action in feed.LAWS:
                row.extend((entry[law][action]["linear"], entry[law][action]["penalty"]))
        basis.append(row)
    return supported(basis)
