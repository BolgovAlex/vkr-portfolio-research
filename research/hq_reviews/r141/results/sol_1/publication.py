"""Проверка поддержки оборота и разностей перед публикацией"""

from collections import Counter


def nonzero(row):
    return sum(x != 0 for x in row)


def sparse(row, ready):
    def small(values):
        return 0 < nonzero(values) < 5

    if small(row):
        return True
    center = Counter(row).most_common(1)[0][0]
    if small(x - center for x in row):
        return True
    groups = {r: Counter(x for x, flag in zip(row, ready, strict=True) if r == flag).most_common(1)[0][0]
              for r in dict.fromkeys(ready)}
    return small(x - groups[r] for x, r in zip(row, ready, strict=True))


def visible_turnover(vectors, ready):
    """Сначала контроль M, затем уровни с безопасной разностью к уже открытым"""
    shown = {}
    for book, row in vectors.items():
        if sparse(row, ready):
            continue
        if any(sparse(tuple(x - y for x, y in zip(row, other, strict=True)), ready)
               for other in shown.values()):
            continue
        shown[book] = row
    return set(shown)
