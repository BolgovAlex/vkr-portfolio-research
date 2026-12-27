"""Точное исключение строк и свидетельства для трех одновременных оценок"""

from collections.abc import Mapping, Sequence
from fractions import Fraction
from typing import Literal, TypedDict


Vector = tuple[Fraction, ...]
Exact = int | Fraction
ZERO = Fraction(0)


class Coordinate(TypedDict):
    kind: Literal["DETERMINED", "UNKNOWN", "STOP"]
    value: Fraction | None
    witness: Vector | int | None


class Contradiction(TypedDict):
    weights: Vector
    residual: Fraction


class SliceResult(TypedDict):
    status: Literal["OK", "STOP"]
    rank: int
    augmented_rank: int
    nullity: int
    particular: Vector | None
    residuals: Vector | None
    nullspace: tuple[Vector, ...]
    coordinates: tuple[Coordinate, ...]
    contradiction: Contradiction | None


def _original_rows(
    matrix: Sequence[Sequence[int]], rhs: Sequence[Exact], anchors: Mapping[int, Exact]
) -> tuple[list[Vector], Vector]:
    if len(matrix) != 3 or len(rhs) != 3:
        raise ValueError("Ожидаются ровно три уравнения по счетам H, B и M")
    width = len(matrix[0])
    if any(len(row) != width for row in matrix):
        raise ValueError("Число столбцов должно совпадать во всех уравнениях")
    if any(type(value) is not int for row in matrix for value in row):
        raise ValueError("Коэффициенты уравнений по счетам должны быть целыми")
    if any(type(column) is not int or not 0 <= column < width for column in anchors):
        raise ValueError("Номер столбца якоря за пределами системы")
    if any(type(value) not in (int, Fraction) for value in (*rhs, *anchors.values())):
        raise ValueError("Правые части должны быть точными рациональными числами")

    rows = [tuple(Fraction(value) for value in row) for row in matrix]
    values = [Fraction(value) for value in rhs]
    for column in sorted(anchors):
        rows.append(tuple(Fraction(j == column) for j in range(width)))
        values.append(Fraction(anchors[column]))
    return rows, tuple(values)


def _eliminate(rows: list[list[Fraction]], width: int) -> dict[int, int]:
    """Преобразует коэффициенты, правую часть и веса исходных строк вместе"""
    pivots: dict[int, int] = {}
    target = 0
    for column in range(width):
        pivot = next((i for i in range(target, len(rows)) if rows[i][column]), None)
        if pivot is None:
            continue
        rows[target], rows[pivot] = rows[pivot], rows[target]
        normalizer = rows[target][column]
        if normalizer != 1:
            rows[target] = [value / normalizer for value in rows[target]]
        for i, row in enumerate(rows):
            multiplier = row[column]
            if i != target and multiplier:
                rows[i] = [a - multiplier * b for a, b in zip(row, rows[target], strict=True)]
        pivots[column] = target
        target += 1
    return pivots


def _nullspace(rows: list[list[Fraction]], pivots: dict[int, int], width: int) -> tuple[Vector, ...]:
    basis = []
    for free in range(width):
        if free in pivots:
            continue
        direction = [Fraction(j == free) for j in range(width)]
        for column, pivot in pivots.items():
            direction[column] = -rows[pivot][free]
        basis.append(tuple(direction))
    return tuple(basis)


def solve_slice(
    matrix: Sequence[Sequence[int]], rhs: Sequence[Exact], anchors: Mapping[int, Exact] | None = None
) -> SliceResult:
    """Решает A p = b над Q без ограничений на знак свободных координат.

    У DETERMINED поле witness содержит веса исходных строк, у UNKNOWN номер
    направления в nullspace с ненулевой компонентой данной координаты.
    Исходные строки идут в порядке H, B, M и затем по возрастанию столбца якоря.
    Остатки совместной системы заданы как A p - b. У противоречия residual
    равен правой части комбинации, у которой левая часть тождественно нулевая.
    """
    original, values = _original_rows(matrix, rhs, {} if anchors is None else anchors)
    width = len(original[0])
    height = len(original)
    rows = [
        [*row, values[i], *(Fraction(i == j) for j in range(height))]
        for i, row in enumerate(original)
    ]
    pivots = _eliminate(rows, width)
    rank = len(pivots)
    basis = _nullspace(rows, pivots, width)
    conflict = next((row for row in rows[rank:] if row[width]), None)
    if conflict is not None:
        return {
            "status": "STOP",
            "rank": rank,
            "augmented_rank": rank + 1,
            "nullity": width - rank,
            "particular": None,
            "residuals": None,
            "nullspace": basis,
            "coordinates": tuple(Coordinate(kind="STOP", value=None, witness=None) for _ in range(width)),
            "contradiction": {"weights": tuple(conflict[width + 1:]), "residual": conflict[width]},
        }

    particular = tuple(rows[pivots[j]][width] if j in pivots else ZERO for j in range(width))
    residuals = tuple(
        sum((coefficient * price for coefficient, price in zip(row, particular, strict=True)), ZERO) - value
        for row, value in zip(original, values, strict=True)
    )
    coordinates: list[Coordinate] = []
    for j in range(width):
        direction_index = next((i for i, vector in enumerate(basis) if vector[j]), None)
        if direction_index is not None:
            coordinates.append({"kind": "UNKNOWN", "value": None, "witness": direction_index})
        else:
            weights = tuple(rows[pivots[j]][width + 1:])
            coordinates.append({"kind": "DETERMINED", "value": particular[j], "witness": weights})
    return {
        "status": "OK",
        "rank": rank,
        "augmented_rank": rank,
        "nullity": width - rank,
        "particular": particular,
        "residuals": residuals,
        "nullspace": basis,
        "coordinates": tuple(coordinates),
        "contradiction": None,
    }
