"""Точная проверка постоянства J1 на непустом компактном X.

Единица счета e. Форма (a_1, ..., a_r, b) означает a*x+b.
domain задает неравенства <= 0. forms задан в порядке от лучшего ключа
к худшему, для каждого пакета содержит все маски, включая пустую.
"""

from dataclasses import dataclass
from fractions import Fraction as F
from math import gcd, lcm


@dataclass
class Result:
    constant: bool | None
    samples: dict  # x -> (идентификатор, флаг возврата)
    planes: int
    bases: int


def value(row, x):
    return row[-1] + sum(a * b for a, b in zip(row, x))


def pick(forms, x):
    scores = {q: min(value(row, x) for row in rows) for q, rows in forms.items()}
    best = max(scores.values(), default=0)
    if best <= 1:
        return ("S", True)
    return next((q, False) for q, score in scores.items() if score > 1 and best - score <= 1)


def integers(row):
    denom = lcm(*(c.denominator for c in row))
    return tuple(c.numerator * (denom // c.denominator) for c in row)


def primitive(row):
    scale = gcd(*row)
    if not scale:
        return row
    if next(c for c in row if c) < 0:
        scale = -scale
    return tuple(c // scale for c in row)


def bases(planes, d):
    """Независимые подмножества размера d. В последнем столбце константа."""
    def extend(start, basis):
        if len(basis) == d:
            # Обратный ход. Храним общий знаменатель и целые числители.
            nums, den = [0] * d, 1
            for i, row in reversed(basis):
                s = -row[-1] * den - sum(a * b for a, b in zip(row, nums))
                k = row[i] // gcd(row[i], s)
                nums = [k * c for c in nums]
                nums[i] = s // (row[i] // k)
                den *= k
            yield tuple(nums[:-1]), den
            return
        for j in range(start, len(planes) - (d - len(basis)) + 1):
            v = planes[j]
            for i, row in basis:
                if v[i]:
                    v = primitive(tuple(row[i] * a - v[i] * b for a, b in zip(v, row)))
            pivot = next((i for i in range(d) if v[i]), None)
            if pivot is not None:
                yield from extend(j + 1, basis + ((pivot, v),))

    yield from extend(0, ())


def solve(r, domain, forms, *, complete=True):
    """Решает задачу на обещанном входе. Не восстанавливает список из рынка."""
    if complete is not True:
        return Result(None, {}, 0, 0)
    if type(r) is not int or r < 0:
        raise ValueError("dimension")
    domain = tuple(tuple(row) for row in domain)
    forms = {q: tuple(dict.fromkeys(tuple(row) for row in rows)) for q, rows in forms.items()}
    if not all(forms.values()):
        raise ValueError("no masks")
    masks = set(row for rows in forms.values() for row in rows)
    for row in (*domain, *masks):
        if len(row) != r + 1 or any(type(c) not in (int, F) for c in row):
            raise ValueError("expected exact rational coefficients")
    constraints = tuple(integers(row) for row in domain)
    equations = {(0,) * r + (1, -1)}
    for row in constraints:
        if any(row[:-1]):
            equations.add(primitive(row[:-1] + (0, row[-1])))
    for row in masks:
        for shift in (0, 1):
            equations.add(primitive(integers(row[:-1] + (-1, row[-1] - shift))))
    points, count = set(), 0
    for nums, den in bases(sorted(equations), r + 1):
        count += 1
        if all(sum(a * b for a, b in zip(row, nums)) + row[-1] * den <= 0
               for row in constraints):
            points.add(tuple(F(c, den) for c in nums))
    if not points:
        raise ValueError("no projections, check the domain promise")
    samples = {x: pick(forms, x) for x in sorted(points)}
    return Result(len(set(samples.values())) == 1, samples, len(equations), count)
