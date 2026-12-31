"""Компоненты и непересекающиеся окна годовых потерь"""

from collections import Counter
from math import isfinite

from r141.feed import LIMIT, YEAR


def exceedance_starts(losses):
    """Начала окон со строгим превышением"""
    if any(not isfinite(loss) for loss in losses):
        raise ValueError("NONFINITE_LOSS")
    return tuple(i for i, loss in enumerate(losses) if loss > LIMIT)


def month_counts(starts):
    """Кратность месяца во множестве полуоткрытых интервалов"""
    return Counter(month for start in starts for month in range(start, start + YEAR))


def interval_counts(starts):
    """Компоненты и наибольшая непересекающаяся выборка по порядку правых краев"""
    groups = disjoint = longest = run = 0
    previous_end = next_free = 0
    for start in starts:
        end = start + YEAR
        if start >= previous_end:
            groups += 1
            run = 0
        run += 1
        longest = max(longest, run)
        previous_end = end
        if start >= next_free:
            disjoint += 1
            next_free = end
    return groups, disjoint, longest


def clusters(x):
    """Сводка по строгим превышениям, без дат и значений потерь"""
    starts = exceedance_starts(x)
    counts = month_counts(starts)
    groups, disjoint, longest = interval_counts(starts)
    return {
        "above": len(starts), "groups": groups, "disjoint": disjoint,
        "union_months": len(counts), "peak": max(counts.values(), default=0), "longest": longest,
    }
