"""Совместная достижимость знаков двух линейных форм и их суммы"""

import json
from fractions import Fraction as Q
from math import floor
from itertools import combinations, product

from attribution import PAIRS, VARIABLE, check


def sign(x):
    return int(x > 0) - int(x < 0)


def symbol(value):
    return ("-", "0", "+")[value+1]


def signs(form):
    if form is None:
        return set()
    lo, hi = form.ends()
    possible = set()
    if lo == "-INF" or lo < 0:
        possible.add(-1)
    if hi == "+INF" or hi > 0:
        possible.add(1)
    if not form.base or len(possible) == 2:
        possible.add(0)
    return possible


def feasible(rows, n):
    """Исключение переменных в системе c + a x ≥ 0 или > 0 с обратной подстановкой"""
    if n == 0:
        return () if all(c > 0 or (not strict and c == 0) for c, _, strict in rows) else None
    lower, upper, rest = [], [], []
    for c, a, strict in rows:
        last = a[-1]
        if last == 0:
            rest.append((c, a[:-1], strict))
        else:
            bound = (-c/last, tuple(-v/last for v in a[:-1]), strict)
            (lower if last > 0 else upper).append(bound)
    for (l, la, ls), (u, ua, us) in product(lower, upper):
        rest.append((u-l, tuple(b-a for a, b in zip(la, ua)), ls or us))
    solution = feasible(rest, n-1)
    if solution is None:
        return None

    def evaluate(bound):
        c, a, _ = bound
        return c + sum(v*x for v, x in zip(a, solution))

    low = max(map(evaluate, lower))
    if upper:
        high = min(map(evaluate, upper))
        if high == low:
            value = low
        else:
            denominator = 1 + floor(1/(high-low))
            value = Q(floor(denominator*low)+1, denominator)
    else:
        value = Q(floor(low)+1)
    return (*solution, value)


def attainable(forms):
    """В плоскости нужны не более двух неотрицательных множителей лучей"""
    a, b, total = forms
    check(a.add(b) == total, "joint sum")
    variables = sorted(a.slopes.keys() | b.slopes.keys())
    targets = set(product(*(signs(f) for f in forms)))
    # У суммы двух неотрицательных или двух неположительных чисел знак предопределен
    targets = {(i, j, k) for i, j, k in targets if i*j < 0 or sign(i+j) == k}
    answers = {}
    for size in range(min(2, len(variables))+1):
        for chosen in combinations(variables, size):
            if not targets:
                return answers
            rays = [tuple(f.slopes.get(v, Q()) for v in chosen) for f in forms]
            if size == 2 and rays[0][0]*rays[1][1] == rays[0][1]*rays[1][0]:
                continue
            nonnegative = [(Q(), tuple(Q(int(i == j)) for i in range(size)), False)
                           for j in range(size)]
            for target in sorted(targets):
                rows = nonnegative.copy()
                for f, coeff, expected in zip(forms, rays, target):
                    for direction in ((expected,) if expected else (1, -1)):
                        rows.append((direction*f.base, tuple(direction*c for c in coeff), expected != 0))
                solution = feasible(rows, size)
                if solution is not None:
                    z = {v: x for v, x in zip(chosen, solution) if x}
                    check(all(x > 0 for x in z.values()), "domain")
                    check(tuple(sign(f.value(z)) for f in forms) == target, "signs")
                    answers[target] = z
                    targets.remove(target)
    return answers


def joint_rows(k, triplet):
    """Оси либо три пары одного члена, либо выбор, доля и сумма внутри пары"""
    families = [(term, "ALL", [triplet[p][term] for p in PAIRS]) for term in VARIABLE]
    for pair in PAIRS:
        f = triplet[pair]
        families.append(("PARTS", pair, [f["selection"], f["exposure"], f["projected_diff"]]))
        families.append(("COST", pair, [f["net"], f["fee_diff"], f["projected_diff"]]))
    for family, pair, forms in families:
        for target, z in sorted(attainable(forms).items()):
            values = [f.value(z) for f in forms]
            yield k | dict(family=family, pair=pair, signs="".join(map(symbol, target)),
                           z=json.dumps({v: str(x) for v, x in z.items()}, sort_keys=True),
                           first=values[0], second=values[1], third=values[2])
