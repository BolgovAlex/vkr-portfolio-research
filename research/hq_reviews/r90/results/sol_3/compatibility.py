"""Точная проверка совместимости количества акций и остатка NAV."""

from dataclasses import dataclass
from fractions import Fraction
from itertools import combinations


def reduced(rows, width):
    """Гаусс-Жордан по столбцам с сохранением точного ранга."""
    matrix = [[Fraction(x) for x in row] for row in rows]
    pivots = []
    for col in range(width):
        first = len(pivots)
        pivot = next((i for i in range(first, len(matrix)) if matrix[i][col]), None)
        if pivot is None:
            continue
        matrix[first], matrix[pivot] = matrix[pivot], matrix[first]
        scale = matrix[first][col]
        matrix[first] = [x / scale for x in matrix[first]]
        for i, row in enumerate(matrix):
            if i != first and row[col]:
                matrix[i] = [x - row[col] * y for x, y in zip(row, matrix[first], strict=True)]
        pivots.append(col)
    return matrix, tuple(pivots)


def _vertices(coefficients, rhs, width, rank, active):
    # Ненулевые столбцы ограничены сверху строкой с положительным коэффициентом
    # Вершину задает независимая опора, дополненная нулевыми координатами до базиса
    vertices = set()
    for basis in combinations(active, rank):
        rows = [tuple(row[j] for j in basis) + (value,)
                for row, value in zip(coefficients, rhs, strict=True)]
        matrix, pivots = reduced(rows, rank + 1)
        if pivots != tuple(range(rank)) or any(row[-1] < 0 for row in matrix[:rank]):
            continue
        vertex = [Fraction(0)] * width
        for row, j in zip(matrix[:rank], basis, strict=True):
            vertex[j] = row[-1]
        vertices.add(tuple(vertex))
    return tuple(sorted(vertices))


@dataclass(frozen=True, slots=True)
class Solution:
    rank: int
    augmented_rank: int
    equation_count: int
    zero_columns: tuple
    linear_fixed: tuple
    vertices: tuple
    checked_rows: tuple

    @property
    def linear_compatible(self):
        return self.rank == self.augmented_rank

    @property
    def nonnegative_compatible(self):
        return bool(self.vertices)

    @property
    def independent_checks(self):
        return self.equation_count - self.rank

    def bounds(self, column):
        if not self.vertices:
            return None, None, "EMPTY"
        low = min(row[column] for row in self.vertices)
        if column in self.zero_columns:
            return low, None, "UNBOUNDED"
        high = max(row[column] for row in self.vertices)
        return low, high, "FIXED" if low == high else "INTERVAL"


def solve(coefficients, rhs, width):
    """Полная область Nx=b при x >= 0, N из неотрицательных количеств.

    Область задана выпуклой оболочкой вершин и свободными лучами по
    нулевым столбцам. Для пустой области сохраняется результат проверки рангов.
    """
    coefficients = tuple(tuple(row) for row in coefficients)
    rhs = tuple(rhs)
    if (len(coefficients) != len(rhs) or width < 0
            or any(len(row) != width or any(q < 0 for q in row) for row in coefficients)):
        raise ValueError("INVALID_QUANTITY_MATRIX")
    active = tuple(j for j in range(width) if any(row[j] for row in coefficients))
    zeros = tuple(j for j in range(width) if j not in active)
    joint = [(*row, value) for row, value in zip(coefficients, rhs, strict=True)]
    matrix, pivots = reduced(joint, width + 1)
    augmented_rank = len(pivots)
    inconsistent = width in pivots
    rank = augmented_rank - inconsistent
    fixed = [None] * width
    vertices = ()
    if not inconsistent:
        for i, j in enumerate(pivots):
            if sum(bool(value) for value in matrix[i][:-1]) == 1:
                fixed[j] = matrix[i][-1]
        vertices = _vertices(coefficients, rhs, width, rank, active)
    # Одно изменение b_i обнаружимо равенствами, если ранг без строки i тот же
    checked = tuple(i for i in range(len(rhs))
                    if len(reduced(coefficients[:i] + coefficients[i + 1:], width)[1]) == rank)
    return Solution(rank, augmented_rank, len(rhs), zeros, tuple(fixed), vertices, checked)
