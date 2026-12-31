"""Точные границы массы строгих превышений при фиксированных равномерных выборках"""


def _permutation(left, right, shift):
    """Циклический сдвиг рангов с возвратом к исходным индексам"""
    n = len(left)
    matched = [0] * n
    for i, original in enumerate(left):
        matched[original] = right[(i + shift) % n]
    return tuple(matched)


def _extremes(x, y, den):
    """Две границы в единицах 1/n и их свидетели только в памяти"""
    n = len(x)
    if not n or len(y) != n or type(den) is not int or den <= 0:
        raise ValueError("Размеры или знаменатель")
    if any(type(v) is not int or v <= 0 for sample in (x, y) for v in sample):
        raise ValueError("Нужны положительные целые числители")

    left = sorted(range(n), key=x.__getitem__, reverse=True)
    right = sorted(range(n), key=y.__getitem__)
    cutoff = 3 * den
    low = skipped = width = 0
    for i, original in enumerate(left):
        # При убывании X нарушающий префикс столбцов может только расширяться
        a = 4 * x[original]
        while width < n and a * y[right[width]] < cutoff:
            width += 1
        low = max(low, width - i)
        skipped = max(skipped, i + 1 - width)

    high = n - skipped
    best = _permutation(left, right, low)
    worst = _permutation(left, right, -skipped)
    if not 0 <= low <= high <= n:
        raise ValueError("Несовместимые границы")
    for value, witness in ((low, best), (high, worst)):
        if len(set(witness)) != n or sum(
            4 * a * y[j] < cutoff for a, j in zip(x, witness, strict=True)
        ) != value:
            raise ValueError("Граница не достигнута")
    return low, high, best, worst


def bounds(rows) -> dict:
    """Минимум и максимум числа нарушений на каждой дате в порядке входа"""
    low, high = [], []
    for row in rows:
        lower, upper, _, _ = _extremes(row["x"], row["y"], row["den"])
        low.append(lower)
        high.append(upper)
    return dict(low=tuple(low), high=tuple(high))
