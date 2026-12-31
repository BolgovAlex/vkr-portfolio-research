"""Зависимость знака разности ES от одного календарного отрезка"""

from collections import Counter
from itertools import accumulate, chain
from math import isfinite

from r142 import feed


def sign(value):
    return "negative" if value < 0 else "positive" if value > 0 else "zero"


def survivors(n, start):
    """Индексы исходных окон вне удаляемых двенадцати месяцев"""
    first = max(0, start - feed.YEAR + 1)
    stop = min(n, start + feed.YEAR)
    return chain(range(first), range(stop, n))


def deletions(x, y):
    if not x or len(x) != len(y) or not all(isfinite(v) for v in chain(x, y)):
        raise ValueError("LOSS_SERIES")
    signs = dict.fromkeys(("negative", "zero", "positive"), 0)
    sizes = Counter()
    unknown = 0
    for start in range(len(x)):
        keep = tuple(survivors(len(x), start))
        sizes[len(keep)] += 1
        if not keep:
            unknown += 1
            continue
        a = tuple(x[i] for i in keep)
        b = tuple(y[i] for i in keep)
        wx = feed.tail(a)[1]
        wy = feed.tail(b)[1]
        gap = feed.average(a, wx) - feed.average(b, wy)
        signs[sign(gap)] += 1
    return signs, sizes, unknown


def overlap(w):
    """Месячная кратность и максимум непересекающихся окон"""
    if not w or any(not isfinite(weight) or weight < 0 for weight in w):
        raise ValueError("WINDOW_WEIGHTS")
    edges = [0] * (len(w) + feed.YEAR)
    last_end = disjoint = 0
    for i, weight in enumerate(w):
        if weight <= 0:
            continue
        end = i + feed.YEAR
        edges[i] += 1
        edges[end] -= 1
        if i >= last_end:
            # У всех окон одна длина, поэтому выбираем ближайший конец
            disjoint += 1
            last_end = end
    return tuple(accumulate(edges[:-1])), disjoint


def dependence(case):
    x, y, w = (case[k] for k in ("x", "y", "w"))
    if len(x) != len(w):
        raise ValueError("WINDOW_WEIGHTS")
    signs, _, _ = deletions(x, y)
    counts, disjoint = overlap(w)
    return dict(**signs, covered=sum(v > 0 for v in counts), disjoint=disjoint)
