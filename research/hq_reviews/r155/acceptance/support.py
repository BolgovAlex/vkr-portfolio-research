"""Опора любого нормированного линейного контраста опубликованных средних"""

from fractions import Fraction as Q
from pathlib import Path
import sys

import numpy as np
from scipy.linalg import qr

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from r155 import feed
from r155.results.sol_2.api import _cases

EPS = Q(1, 10**10)


def certified(block):
    """Численный поиск свидетеля, проверка только в рациональных числах"""
    a = np.array(block, dtype=float)
    n = a.shape[1]
    if len(block) < n:
        return False
    piv = qr(a.T, pivoting=True, mode="economic")[2][:n]
    try:
        witness = np.linalg.inv(a[piv])
    except np.linalg.LinAlgError:
        return False
    if not np.isfinite(witness).all():
        return False
    cols = list(zip(*(block[i] for i in piv), strict=True))
    for j, weights in enumerate(witness):
        row = tuple(Q.from_float(float(w)) for w in weights)
        residual = sum(
            abs(int(j == k) - sum(r * x for r, x in zip(row, col, strict=True)))
            for k, col in enumerate(cols)
        )
        if residual + EPS * sum(map(abs, row)) >= 1:
            return False
    return True


def supported(columns):
    rows = list(zip(*columns, strict=True))
    feed.require(len(rows) == feed.ORIGINS == 199 and feed.YEAR == 12, "Горизонт опоры")
    start = count = 0
    for end in range(1, len(rows) + 1):
        if end - start >= len(columns) and certified(rows[start:end]):
            count += 1
            if count == 5:
                return True
            # Первый следующий старт минимум на год позже последнего взятого
            start = end - 1 + feed.YEAR
    return False


def examples():
    # Даже если отдельные штрафы велики, в B − 3H остался один вклад
    h = [Q(1, 100)] * 199
    b = [3 * x for x in h]
    b[80] += Q(1, 100)
    feed.require(not supported([h, b]), "Редкий остаток")
    feed.require(supported([[Q(1)] * 199, [Q(i % 2) for i in range(199)]]), "Опора")
    feed.require(not supported([[EPS] * 199]), "Строгий порог")


def check(root):
    rows, outcomes = feed.panel(root, evaluate=True)
    columns = [[Q(1)] * 199]
    for book in feed.BOOKS:
        cases = _cases(rows[book], outcomes[book])
        columns.extend(([c.adj for c in cases], [c.ind for c in cases]))
    feed.require(supported(columns), "Недостаточно опоры для публикации штрафов")


if __name__ == "__main__":
    examples()
    if len(sys.argv) > 1:
        check(Path(sys.argv[1]))
        print("PASS support")
