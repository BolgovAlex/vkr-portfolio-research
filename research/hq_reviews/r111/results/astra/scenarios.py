"""Перестановки прошлых наблюдений и совместная доля нижнего хвоста"""

from fractions import Fraction
from math import isfinite


def _shape(matrix):
    if type(matrix) is not list or not matrix or type(matrix[0]) is not list:
        raise ValueError("STOP matrix")
    d = len(matrix[0])
    for row in matrix:
        if type(row) is not list or len(row) != d:
            raise ValueError("STOP row shape")
        if any(type(x) is not float or not isfinite(x) or x < -1 for x in row):
            raise ValueError("STOP value")
    return len(matrix), d


def scenario(matrix, mode):
    """Вернуть новую матрицу с неизменными выборками по столбцам"""
    n, d = _shape(matrix)
    if mode == "SYNC":
        return [row.copy() for row in matrix]
    if mode == "SHIFT":
        return [[matrix[(s + 7*j) % n][j] for j in range(d)] for s in range(n)]
    if mode == "SORT":
        columns = [sorted(col) for col in zip(*matrix)]
        return [[col[s] for col in columns] for s in range(n)]
    raise ValueError("STOP mode")


def contributions(matrix, k):
    """Масса хвоста и сумма произведений по парам в каждой строке, число разделенных границ"""
    n, _ = _shape(matrix)
    if type(k) is not int or not 1 <= k <= n:
        raise ValueError("STOP k")
    mass: list[int | Fraction] = [0] * n
    pairs: list[int | Fraction] = [0] * n
    ties = 0
    for col in zip(*matrix):
        cut = sorted(col)[k-1]
        below = sum(x < cut for x in col)
        equal = col.count(cut)
        split = k - below < equal
        ties += int(split)
        share = Fraction(k - below, equal) if split else 1
        for s, x in enumerate(col):
            if x <= cut:
                weight = 1 if x < cut else share
                # Новая отметка образует одну пару с каждой из уже учтенных
                pairs[s] += weight * mass[s]
                mass[s] += weight
    return mass, pairs, ties


def exact_tail(matrix, k):
    """Доля до преобразования в float и число столбцов с разделенными повторами"""
    mass, pairs, ties = contributions(matrix, k)
    n, d = len(matrix), len(matrix[0])
    if sum(mass) != d * k:
        raise ArithmeticError("STOP tail mass")
    if d < 2:
        return None, ties
    return Fraction(sum(pairs), n * (d * (d - 1) // 2)), ties


def tail(matrix, k):
    """Доля в единицах, при отсутствии пары столбцов не определена"""
    value, _ = exact_tail(matrix, k)
    return None if value is None else float(value)


def transfer(matrix, ordered):
    """Назначить упорядоченные значения по рангам SYNC, совпадения разрешать по времени"""
    n, d = _shape(matrix)
    if _shape(ordered) != (n, d):
        raise ValueError("STOP incompatible samples")
    result = [[] for _ in range(n)]
    for j in range(d):
        if any(ordered[s][j] < ordered[s-1][j] for s in range(1, n)):
            raise ValueError("STOP unordered column")
        order = sorted(range(n), key=lambda s: (matrix[s][j], s))
        for rank, s in enumerate(order):
            result[s].append(ordered[rank][j])
    return result
