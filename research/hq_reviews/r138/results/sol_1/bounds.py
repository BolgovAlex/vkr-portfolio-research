"""Разложение изменения нижней огибающей трех ограничений"""

from fractions import Fraction
from itertools import combinations, pairwise


CAUSES = ("stock_cap", "individual_caps", "cash", "joint")


def line(caps, a, fixed=0):
    saturated = [cap for cap in caps if cap <= a / 10]
    return Fraction(len(caps) - len(saturated), 10), sum(saturated, fixed)


def limits(a, targets, held, budget):
    individual = sum(min(a / 10, limit) for limit in targets)
    cash = budget + sum(min(a / 10, limit) for limit in held)
    return Fraction(4, 5) * a, individual, cash


def loss_by_limit(start, end, c, w, cash_budget):
    """Каждый участок роста учитывается один раз, включая совпавшие границы"""
    lo, hi, budget = map(Fraction, (start, end, cash_budget))
    targets = tuple(map(Fraction, w))
    held = tuple(min(Fraction(old), target) for old, target in zip(c, targets, strict=True))
    pieces = dict.fromkeys(CAUSES, Fraction(0))
    lower = limits(lo, targets, held, budget)
    upper = limits(hi, targets, held, budget)
    active = tuple(cause for cause, value in zip(CAUSES[:3], lower) if value == min(lower))
    knots = {lo, hi}
    knots.update(10 * cap for cap in (*targets, *held) if lo < 10 * cap < hi)
    for left, right in pairwise(sorted(knots)):
        middle = (left + right) / 2
        lines = ((Fraction(4, 5), Fraction(0)),
                 line(targets, middle), line(held, middle, budget))
        cuts = {left, right}
        for (m1, y1), (m2, y2) in combinations(lines, 2):
            if m1 != m2:
                root = (y2 - y1) / (m1 - m2)
                if left < root < right:
                    cuts.add(root)
        for begin, finish in pairwise(sorted(cuts)):
            probe = (begin + finish) / 2
            values = [m * probe + y for m, y in lines]
            winners = [i for i, value in enumerate(values) if value == min(values)]
            cause = CAUSES[winners[0]] if len(winners) == 1 else "joint"
            pieces[cause] += lines[winners[0]][0] * (finish - begin)
    if sum(pieces.values()) != min(upper) - min(lower):
        raise ArithmeticError("Разложение огибающей")
    return pieces, active, min(lower), min(upper)
