"""Опора агрегатов на непересекающихся годовых исходах"""

from itertools import product
from math import lcm

from api import feed


MIN_WINDOWS = 5
EPS_DENOMINATOR = 10 ** 10


def support(values, threshold):
    """Максимальное число отмеченных окон без общих месяцев"""
    next_free = 0
    count = 0
    for start, value in enumerate(values):
        if start >= next_free and abs(value) > threshold:
            count += 1
            next_free = start + feed.YEAR
    return count


def _options(adj, ind):
    # Все остатки сумм и разностей из публикуемых adj, ind и ind − adj
    weights = {(a - d, b + d) for a, b, d in product((-1, 0, 1), repeat=3)}
    return tuple(tuple(a * x + b * y for x, y in zip(adj, ind, strict=True))
                 for a, b in sorted(weights))


def _enough_combined(vectors, threshold):
    next_free = 0
    count = 0
    nonzero = False
    for start, parts in enumerate(zip(*vectors, strict=True)):
        if start >= next_free:
            value = sum(parts)
            nonzero |= value != 0
            if abs(value) > threshold:
                count += 1
                if count == MIN_WINDOWS:
                    return True
                next_free = start + feed.YEAR
    return not nonzero


def publishable(by_book):
    """Допуск ошибки и ее разности для совместного выпуска четырех книг"""
    unit = lcm(*(value.denominator for pair in by_book.values()
                 for vector in pair for value in vector))
    threshold = unit // EPS_DENOMINATOR
    released = []
    allowed = set()
    for book, pair in by_book.items():
        adj, ind = (tuple(value.numerator * (unit // value.denominator) for value in vector)
                    for vector in pair)
        delta = tuple(y - x for x, y in zip(adj, ind, strict=True))
        if min(support(vector, threshold) for vector in (adj, ind, delta)) < MIN_WINDOWS:
            continue
        choices = _options(adj, ind)
        if all(_enough_combined(vectors, threshold) for vectors in product(*released, choices)):
            released.append(choices)
            allowed.add(book)
    return allowed
