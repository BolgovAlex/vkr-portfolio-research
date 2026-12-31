"""Точный контроль малой поддержки совместно публикуемых средних"""

from collections import Counter
from fractions import Fraction
from itertools import combinations


MIN_SUPPORT = 5


def support(row):
    return sum(bool(x) for x in row)


def with_constant_removed(row, groups):
    constants = {key: Counter(v for v, g in zip(row, groups) if g == key).most_common(1)[0][0]
                 for key in dict.fromkeys(groups)}
    return tuple(v - constants[g] for v, g in zip(row, groups, strict=True))


def eliminate(row, pivot, unit):
    return tuple(a - row[pivot] * b for a, b in zip(row, unit, strict=True)) if row[pivot] else row


def reduce_row(row, basis):
    for pivot, unit in basis:
        row = eliminate(row, pivot, unit)
    return row


def unit_row(row):
    pivot = next(i for i, v in enumerate(row) if v)
    return pivot, tuple(v / row[pivot] for v in row)


def release(columns, groups, *, known=(), related=()):
    """Скрыть и сам малый вклад, и восстановление его суммы из других строк"""
    n = len(groups)
    vectors = tuple(columns.values())
    ones = (Fraction(1),) * n
    indicators = tuple(tuple(Fraction(g == label) for g in groups) for label in dict.fromkeys(groups))
    references = (ones, *indicators, *known)
    protected = set()

    def protect(row):
        for residual in (row, with_constant_removed(row, ("all",) * n),
                         with_constant_removed(row, groups)):
            if 0 < support(residual) < MIN_SUPPORT:
                protected.add(residual)

    for row in (*vectors, *related):
        protect(row)
    for a, b in combinations((*vectors, *known), 2):
        protect(tuple(x - y for x, y in zip(a, b, strict=True)))
        protect(tuple(x + y for x, y in zip(a, b, strict=True)))

    basis = []
    for row in references:
        reduced = reduce_row(row, basis)
        if any(reduced):
            basis.append(unit_row(reduced))
    guards = [residual for row in protected if any(residual := reduce_row(row, basis))]

    report = {}
    for key, row in columns.items():
        count = support(row)
        mean = sum(row, Fraction(0)) / n
        if 0 < count < MIN_SUPPORT:
            mean = None
        elif any(reduced := reduce_row(row, basis)):
            pivot, unit = unit_row(reduced)
            trial = [eliminate(g, pivot, unit) for g in guards]
            if all(map(any, trial)):
                guards = trial
                basis.append((pivot, unit))
            else:
                mean = None
        report[key] = mean
    return report
