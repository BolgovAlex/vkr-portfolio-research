"""Среднее, генеральная ковариация и эффективная размерность."""

from math import fsum, isfinite, sqrt


def _width(matrix):
    if type(matrix) is not list or not matrix or type(matrix[0]) is not list:
        raise ValueError("STOP: ожидается непустая матрица из списков")
    width = len(matrix[0])
    for row in matrix:
        if type(row) is not list or len(row) != width:
            raise ValueError("STOP: строки матрицы имеют несовместимую форму")
        if any(type(value) is not float or not isfinite(value) for value in row):
            raise ValueError("STOP: элементы матрицы должны быть конечными float")
    return width


def _mean(values):
    n = len(values)
    try:
        return fsum(values) / n
    except OverflowError:
        return fsum(value / n for value in values)


def moments(matrix):
    """Пара (список средних, симметричная ковариация с делителем n)."""
    width = _width(matrix)
    root_n = sqrt(len(matrix))
    averages, centered = [], []
    for column in zip(*matrix):
        mean = _mean(column)
        delta = [value - mean for value in column]
        if not all(map(isfinite, delta)):
            raise ValueError("STOP: центрированные значения выходят за диапазон float")
        correction = _mean(delta)
        averages.append(mean)
        centered.append([(value - correction) / root_n for value in delta])

    covariance = [[0.0] * width for _ in range(width)]
    try:
        for i in range(width):
            for j in range(i, width):
                value = fsum(x * y for x, y in zip(centered[i], centered[j]))
                if not isfinite(value):
                    raise ValueError("STOP: ковариация выходит за диапазон float")
                covariance[i][j] = covariance[j][i] = value
    except OverflowError as error:
        raise ValueError("STOP: ковариация выходит за диапазон float") from error
    return averages, covariance


def dimension(cov):
    """Представляет отношение следов в масштабе максимального элемента."""
    if type(cov) is list and not cov:
        return None
    d = _width(cov)
    if len(cov) != d:
        raise ValueError("STOP: ковариация должна быть квадратной")
    if any(cov[i][i] < 0 for i in range(d)) or any(
        cov[i][j] != cov[j][i] for i in range(d) for j in range(i)
    ):
        raise ValueError("STOP: ковариация должна быть симметричной с неотрицательной диагональю")
    scale = max(abs(value) for row in cov for value in row)
    if scale == 0:
        return None
    trace = fsum(cov[i][i] / scale for i in range(d))
    if trace == 0:
        raise ValueError("STOP: ненулевая ковариация с нулевым следом")
    trace_square = fsum((value / scale) ** 2 for row in cov for value in row)
    return trace ** 2 / trace_square
