"""Точные кусочно-линейные оценки по массе сценариев q"""

from bisect import bisect_left
from collections.abc import Iterable, Mapping
from fractions import Fraction
from itertools import combinations, pairwise
from operator import itemgetter


Curve = tuple[tuple[Fraction, Fraction], ...]
Groups = Mapping[str, tuple[Fraction, Fraction]]
Interval = tuple[Fraction, Fraction]


def _ordered(groups: Groups, maximize: bool) -> list[str]:
    masses = [mass for mass, _ in groups.values()]
    if any(mass < 0 for mass in masses) or sum(masses) != 1:
        raise ValueError("Массы групп должны быть неотрицательными и давать в сумме 1")
    direction = -1 if maximize else 1
    return sorted(groups, key=lambda group: (direction * groups[group][1], group))


def extremal_curve(
    groups: Groups, intercept: Fraction = Fraction(0), *, maximize: bool = True
) -> Curve:
    """Вернуть вершины точной верхней или нижней границы"""
    q, total = Fraction(0), Fraction(intercept)
    points = [(q, total)]
    for group in _ordered(groups, maximize):
        mass, slope = groups[group]
        if mass == 0:
            continue
        q += mass
        total += mass * slope
        points.append((q, total))
    return tuple(points)


def allocation(groups: Groups, q: Fraction, *, maximize: bool = True) -> dict[str, Fraction]:
    """Дать достигающие границу массы семейства в совместном законе"""
    if not 0 <= q <= 1:
        raise ValueError("Масса семейства q должна лежать в [0, 1]")
    remaining = Fraction(q)
    result = {}
    for group in _ordered(groups, maximize):
        mass, _ = groups[group]
        assigned = min(remaining, mass)
        result[group] = assigned
        remaining -= assigned
    return result


def value(curve: Curve, q: Fraction) -> Fraction:
    """Вычислить значение на вершине или внутри линейного участка"""
    if not curve[0][0] <= q <= curve[-1][0]:
        raise ValueError("Масса семейства выходит за пределы кривой")
    index = bisect_left(curve, q, key=itemgetter(0))
    right_q, right_value = curve[index]
    if q == right_q:
        return right_value
    left_q, left_value = curve[index - 1]
    return left_value + (right_value - left_value) * (q - left_q) / (right_q - left_q)


def _joint_breakpoints(curves: Iterable[Curve]) -> list[Fraction]:
    return sorted({q for curve in curves for q, _ in curve})


def _remove_collinear_vertices(points: Iterable[tuple[Fraction, Fraction]]) -> Curve:
    vertices = []
    for right in points:
        if len(vertices) >= 2:
            left, middle = vertices[-2:]
            if (middle[1] - left[1]) * (right[0] - middle[0]) == (
                right[1] - middle[1]
            ) * (middle[0] - left[0]):
                vertices.pop()
        vertices.append(right)
    return tuple(vertices)


def maximum(curves: Iterable[Curve]) -> Curve:
    """Вычислить верхнюю огибающую с пересечениями внутри участков"""
    curves = tuple(curves)
    if not curves:
        raise ValueError("Для верхней огибающей нужна хотя бы одна кривая")
    points = _joint_breakpoints(curves)
    crossings = set()
    for left, right in pairwise(points):
        edge_values = [(value(curve, left), value(curve, right)) for curve in curves]
        for (left_a, right_a), (left_b, right_b) in combinations(edge_values, 2):
            left_difference = left_a - left_b
            right_difference = right_a - right_b
            if left_difference * right_difference < 0:
                crossing = left + (right - left) * left_difference / (
                    left_difference - right_difference
                )
                crossings.add(crossing)
    return _remove_collinear_vertices(
        (q, max(value(curve, q) for curve in curves))
        for q in sorted(set(points) | crossings)
    )


def difference(left: Curve, right: Curve) -> Curve:
    """Вычислить разность кривых на общих границах участков"""
    return tuple(
        (q, value(left, q) - value(right, q)) for q in _joint_breakpoints((left, right))
    )


def at_most(curve: Curve, limit: Fraction) -> tuple[Interval, ...]:
    """Дать все замкнутые интервалы q при значении не выше лимита"""
    intervals = []
    for (left, left_value), (right, right_value) in pairwise(curve):
        left_passes = left_value <= limit
        right_passes = right_value <= limit
        if not (left_passes or right_passes):
            continue
        if left_passes != right_passes:
            crossing = left + (right - left) * (limit - left_value) / (
                right_value - left_value
            )
            if left_passes:
                right = crossing
            else:
                left = crossing
        if intervals and intervals[-1][1] == left:
            left, _ = intervals.pop()
        intervals.append((left, right))
    return tuple(intervals)
