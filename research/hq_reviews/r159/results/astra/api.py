"""Ретроспективная граница R159 при точном равенстве оборота"""

from decimal import Context, Decimal, localcontext
from fractions import Fraction as Q
from math import fsum, inf, isfinite, log, nextafter
from typing import NamedTuple

from r159 import feed


class _Term(NamedTuple):
    d: Q
    a: Q
    b: Q
    alpha: Q


def _term(row):
    d, alpha = row["d"], row["alpha"]
    feed.require(isfinite(d) and d >= 0 and 0 <= alpha <= 1, "STOP бюджет")
    a, b = row.get("a"), row.get("b")
    feed.require(a is not None and b is not None, "UNKNOWN исход")
    feed.require(isfinite(a) and isfinite(b) and a > 0 and b > 0, "STOP капитал")
    feed.require(d > 0 or a == b, "STOP разные исходы при нулевом обороте")
    return _Term(Q(d), Q(a), Q(b), Q(alpha))


def _level(terms, indices, amount):
    # На каждом промежутке между узлами приращение расхода равно
    # длине промежутка, умноженной на число внутренних решений
    start = {i: terms[i].d * terms[i].a / (terms[i].b - terms[i].a) for i in indices}
    changes = {}
    for i, left in start.items():
        right = left + terms[i].d
        changes[left] = changes.get(left, 0) + 1
        changes[right] = changes.get(right, 0) - 1
    nodes = sorted(changes)
    prev = nodes[0]
    slope = changes[prev]
    for node in nodes[1:]:
        span = slope * (node - prev)
        if slope > 0 and amount <= span:
            level = prev + amount / slope
            return level, start
        amount -= span
        slope += changes[node]
        prev = node
    raise ValueError("STOP недостижимый бюджет")


def _allocate(terms, budget):
    # x измерен в единицах переменного оборота, не в долях перехода
    up, flat, down = [], [], []
    for i, (d, a, b, _) in enumerate(terms):
        if d:
            group = up if b > a else down if b < a else flat
            group.append(i)
    good = sum((terms[i].d for i in up), Q(0))
    free = sum((terms[i].d for i in flat), Q(0))
    x = [Q(0)] * len(terms)
    if budget < good:
        group, amount = up, budget
    else:
        for i in up:
            x[i] = terms[i].d
        if budget <= good + free:
            for i in flat:
                x[i] = terms[i].d * (budget - good) / free
            return x, Q(0)
        for i in flat:
            x[i] = terms[i].d
        group, amount = down, budget - good - free

    level, start = _level(terms, group, amount)
    for i in group:
        x[i] = max(Q(0), min(terms[i].d, level - start[i]))
    return x, 1 / level


def _log_bounds(ratio):
    if ratio == 1:
        return Q(0), Q(0)
    # Соседи охватывают точное деление, затем округленный логарифм
    with localcontext(Context(prec=50)):
        r = Decimal(ratio.numerator) / Decimal(ratio.denominator)
        return Q(r.next_minus().ln().next_minus()), Q(r.next_plus().ln().next_plus())


def _estimate(rows):
    terms = tuple(map(_term, rows))
    feed.require(len(terms) > 0, "STOP нет проб")
    budget = sum((s.d * s.alpha for s in terms), Q(0))
    mass = sum((s.d for s in terms), Q(0))
    fixed = Q(feed.share(fsum(s.d for s in terms), fsum(s.d * s.alpha for s in terms)))
    feed.require(abs(mass * fixed - budget) <= feed.EPS, "STOP оборот fixed")
    x, mu = _allocate(terms, budget)
    residual = budget - sum(x, Q(0))
    feed.require(residual == 0, "STOP оборот")
    correction = mu * residual
    lo = hi = Q(0)
    support = 0
    direct = []
    for (d, a, b, alpha), cost in zip(terms, x, strict=True):
        feed.require(0 <= cost <= d, "STOP отрезок")
        lam = cost / d if d else alpha
        wealth = a + lam * (b - a)
        if d:
            slope = (b - a) / (d * wealth) - mu
            correction += slope * ((d - cost) if slope > 0 else -cost)
        lower, upper = _log_bounds(wealth / (a + fixed * (b - a)))
        lo += lower
        hi += upper
        support += int(lower > feed.EPS or upper < -feed.EPS)
        direct.append(log(float(wealth)))
    # Касательная к каждому слагаемому двойственной задачи
    feed.require(correction == 0, "STOP двойственный сертификат")
    n = len(terms)
    lower = nextafter(float(lo / n), -inf) if lo else 0.0
    upper = nextafter(float((hi + correction) / n), inf) if hi else 0.0
    feed.require(0 <= upper - lower <= feed.EPS, "STOP зазор")
    return dict(lower=lower, upper=upper, residual=float(abs(residual)), support=support), direct


def oracle(rows):
    """Достижимая и двойственная оценки среднего выигрыша против fixed"""
    return _estimate(rows)[0]
