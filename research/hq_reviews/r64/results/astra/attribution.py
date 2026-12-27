"""Вклады в разность прогнозов B минус H на одной сетке сценариев"""

from fractions import Fraction as Q
from adapter import Band, SCALE, ZERO, log_bp, total


def split(x, y, changes):
    """x и y до комиссии, changes - разности доходностей, включая нулевые"""
    if x == y:
        one = Band(10_000 * SCALE, 10_000 * SCALE)
        return [one.scale(v / (20 * x)) for v in changes]
    gap = log_bp(y / x)
    return [gap.scale(v / (20 * (y - x))) for v in changes]


def check_sum(value, parts):
    residual = value.minus(total(parts))
    if not residual.lo <= 0 <= residual.hi:
        raise ArithmeticError("ATTRIBUTION_MISMATCH")


def leading(parts):
    """Индекс единственного доказанного максимума абсолютного вклада"""
    scores = [p.absolute() for p in parts]
    j = max(range(len(parts)), key=lambda i: scores[i].lo)
    if all(scores[j].lo > v.hi for i, v in enumerate(scores) if i != j):
        return j
    return None


def extremes(values):
    return (Band(min(x.lo for x in values), min(x.hi for x in values)),
            Band(max(x.lo for x in values), max(x.hi for x in values)))


def paired(history, boosted):
    """Полный результат, затем по одному общему исключению без переназначения рангов"""
    h, x = history
    b, y = boosted
    n = len(x)
    diffs = [[v - u for u, v in zip(l, r, strict=True)] for l, r in zip(h, b, strict=True)]
    gaps = [log_bp(v / u) for u, v in zip(x, y, strict=True)]
    rows = [split(u, v, d) for u, v, d in zip(x, y, diffs, strict=True)]
    for gap, row in zip(gaps, rows):
        check_sum(gap, row)
    sums = [total(c) for c in zip(*rows)]
    changes = [sum(c, Q()) for c in zip(*diffs)]
    sx, sy = sum(x, Q()), sum(y, Q())
    for remove in range(-1, n):
        full = remove == -1
        size = n if full else n - 1
        u = (sx if full else sx - x[remove]) / size
        v = (sy if full else sy - y[remove]) / size
        mean = log_bp(v / u)
        indices = [i for i in range(n) if i != remove]
        growth = total(gaps[i] for i in indices).scale(Q(1, size))
        if growth.sign() == "UNKNOWN" and sorted(x[i] for i in indices) == sorted(y[i] for i in indices):
            growth = ZERO
        effects = dict(mean=mean, drag=mean.minus(growth), growth=growth)
        parts = [(s if full else s.minus(row)).scale(Q(1, size))
                 for s, row in zip(sums, rows[remove])]
        check_sum(growth, parts)
        if full:
            mean_parts = split(u, v, [d / size for d in changes])
            check_sum(mean, mean_parts)
        else:
            mean_parts = None
        yield effects, parts, mean_parts


def example():
    """Два типа равновероятных строк, прочие четырнадцать бумаг дают ноль"""
    t = Q(4, 5)
    h = [(Q(), Q()), (t, Q())]
    b = [(Q(), t), (t, -t)]

    def package(rows):
        return rows, [1 + sum(r) / 20 for r in rows]

    result = []
    for order, rows in (("12", b), ("21", b[::-1])):
        effects, parts, _ = next(paired(package(h), package(rows)))
        result.append(dict(order=order, first_bp=parts[0].show(), second_bp=parts[1].show(),
                           total_bp=effects["growth"].show()))
    return result
