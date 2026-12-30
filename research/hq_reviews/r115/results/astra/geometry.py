"""Точная геометрия трех полных ветвей Unocal на общей полуоси"""

from fractions import Fraction
from itertools import combinations, product


def order_at(pairs, x, right=False):
    """Порядок в точке либо сразу справа от нее по значению и наклону"""
    if type(x) not in (int, Fraction) or x < 0:
        raise ValueError("expected exact x >= 0")
    groups = {}
    for branch, (cash, ratio) in pairs.items():
        if type(cash) not in (int, Fraction) or type(ratio) not in (int, Fraction):
            raise ValueError("complete exact pairs required")
        key = (cash + ratio*x, ratio if right else 0)
        groups.setdefault(key, []).append(branch)
    return [tuple(sorted(groups[key])) for key in sorted(groups)]


def interval(pairs, start, end, point):
    order = order_at(pairs, start, right=not point)
    return dict(start=start, end=end if end is not None else "+INF",
                include_start=int(point or start == 0), include_end=int(point),
                lower="=".join(order[0]), upper="=".join(order[-1]),
                increasing_order="<".join("=".join(group) for group in order))


def boundaries(pairs):
    """Все пересечения, границы и открытые интервалы для условий Unocal R115"""
    if len(pairs) != 3:
        raise ValueError("three Unocal pairs required")
    order_at(pairs, 0)
    cuts = {}
    for first, second in combinations(sorted(pairs), 2):
        a, b = pairs[first]
        c, d = pairs[second]
        if b == d:
            raise ValueError("unexpected parallel lines")
        x = Fraction(c-a, b-d)
        if x <= 0 or x in cuts:
            raise ValueError("unexpected Unocal geometry")
        cuts[x] = first, second

    points, intervals = [], []
    previous = Fraction(0)
    for x in sorted(cuts):
        intervals.append(interval(pairs, previous, x, False))
        point = interval(pairs, x, x, True)
        intervals.append(point)
        first, second = cuts[x]
        third, = set(pairs) - {first, second}
        values = {k: a+b*x for k, (a, b) in pairs.items()}
        if values[first] != values[second]:
            raise ArithmeticError("crossing mismatch")
        points.append(dict(x=x, first=first, second=second, value=values[first], third=third,
                           third_value=values[third], lower=point["lower"], upper=point["upper"],
                           tie_at="MAX" if values[first] > values[third] else "MIN",
                           spread=abs(values[first]-values[third])))
        previous = x
    intervals.append(interval(pairs, previous, None, False))
    return points, intervals


def compatibility(pairs):
    """Проверка всех сочетаний координат на совпадение с целой ветвью"""
    cash = {p[0] for p in pairs.values()}
    ratios = {p[1] for p in pairs.values()}
    cells = []
    for c, r in product(sorted(cash), sorted(ratios)):
        names = sorted(k for k, pair in pairs.items() if pair == (c, r))
        cells.append(dict(cash_usd=c, shares_cvx=r, possible=int(bool(names)),
                          branches=" ".join(names) if names else "IMPOSSIBLE",
                          cash_limit="MIN" if c == min(cash) else "MAX" if c == max(cash) else "INTERIOR",
                          share_limit="MIN" if r == min(ratios) else "MAX" if r == max(ratios) else "INTERIOR"))
    return cells
