"""Точные границы суммарной разности потерь Брайера на одной дате"""

from itertools import combinations


DEN = 3600
SCALE = DEN**2


def _terms(p, q, bits):
    if type(bits) is not list or not 2 <= len(bits) <= 16:
        raise ValueError("STOP bits size")
    if any(v is not None and (type(v) is not int or v not in (0, 1)) for v in bits):
        raise ValueError("STOP indicator")
    n = len(bits)
    for forecasts in (p, q):
        if type(forecasts) is not list or len(forecasts) != n * (n-1) // 2:
            raise ValueError("STOP pair count")
        if any(type(x) is not int or not 0 <= x <= DEN for x in forecasts):
            raise ValueError("STOP probability numerator")
    for (i, j), x, y in zip(combinations(range(n), 2), p, q, strict=True):
        yield i, j, x*x - y*y, 2 * DEN * (y-x)


def bounds(p, q, bits):
    """Минимум, максимум и первые достигающие списки в лексикографическом порядке"""
    terms = list(_terms(p, q, bits))
    free = [i for i, b in enumerate(bits) if b is None]
    fixed = 0
    linear = [0] * len(bits)
    earlier = [[] for _ in bits]
    for i, j, base, factor in terms:
        fixed += base
        if bits[i] == 0 or bits[j] == 0 or not factor:
            continue
        if bits[i] is None and bits[j] is None:
            earlier[j].append((i, factor))
        elif bits[i] is None:
            linear[i] += factor
        elif bits[j] is None:
            linear[j] += factor
        else:
            fixed += factor

    current = bits.copy()
    lo = hi = arglo = arghi = None

    def visit(pos, score):
        nonlocal lo, hi, arglo, arghi
        if pos == len(free):
            if lo is None or score < lo:
                lo, arglo = score, current.copy()
            if hi is None or score > hi:
                hi, arghi = score, current.copy()
            return
        j = free[pos]
        current[j] = 0
        visit(pos + 1, score)
        current[j] = 1
        # Каждый член с двумя пропусками входит единожды, на большем индексе
        increment = linear[j] + sum(c for i, c in earlier[j] if current[i])
        visit(pos + 1, score + increment)

    visit(0, fixed)
    return lo, hi, arglo, arghi


def relaxed(p, q, bits):
    """Два послабления и наблюдаемая часть в том же целочисленном масштабе"""
    known_pairs = known_delta = fixed_zero = 0
    free_lo = free_hi = local_lo = local_hi = 0
    for i, j, base, factor in _terms(p, q, bits):
        if bits[i] is not None and bits[j] is not None:
            known_pairs += 1
            known_delta += base + factor * bits[i] * bits[j]
            continue
        low, high = base + min(0, factor), base + max(0, factor)
        free_lo += low
        free_hi += high
        if bits[i] == 0 or bits[j] == 0:
            fixed_zero += 1
            local_lo += base
            local_hi += base
        else:
            local_lo += low
            local_hi += high
    return dict(known_pairs=known_pairs, known_delta=known_delta, fixed_zero=fixed_zero,
                free_lo=known_delta+free_lo, free_hi=known_delta+free_hi,
                local_lo=known_delta+local_lo, local_hi=known_delta+local_hi)
