"""Только искусственные доходности. Веса заданы до обращения к матрице"""

from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
from math import prod

# 6% и 4% для первых двух выпусков, в полном примере еще 14 долей по 5%
PAIR = (Q(6, 100), Q(4, 100))
BASKET = PAIR + (Q(5, 100),)*14


def exchange(row):
    return (row[1], row[0], *row[2:])


def multipliers(rows, weights):
    if min(weights) < 0 or sum(weights) > 1:
        raise ValueError("weights")
    result = []
    for row in rows:
        value = 1+sum(w*Q(r) for w, r in zip(weights, row, strict=True))
        if value <= 0:
            raise ValueError("nonpositive multiplier")
        result.append(value)
    return result


def compare(case, mode, rows, weights) -> dict:
    # До логарифмов все произведения и отношения считаются точными дробями
    base = multipliers(rows, weights)
    swapped = [exchange(r) for r in rows]
    error = multipliers(swapped, weights)
    consistent = multipliers(swapped, exchange(weights))
    if consistent != base:
        raise ValueError("consistent relabeling")
    n = len(rows)
    ratio = prod(error)/prod(base)

    def log_bp(x):
        return (D(x.numerator)/D(x.denominator)).ln()*10000/n

    with localcontext() as ctx:
        ctx.prec = 70
        return dict(case=case, mode=mode, rows=n, columns=len(weights), first=str(weights[0]),
                    second=str(weights[1]), cash=str(1-sum(weights)), min_initial=str(min(base)),
                    min_swapped=str(min(error)), equal_row_count=sum(x == y for x, y in zip(base, error)),
                    initial_log_bp=format(log_bp(prod(base)), ".18f"),
                    wrong_log_bp=format(log_bp(prod(error)), ".18f"),
                    wrong_minus_initial_log_bp=format(log_bp(ratio), ".18f"),
                    coherent_minus_initial_log_bp=format(log_bp(prod(consistent)/prod(base)), ".18f"),
                    wrong_minus_initial_simple_bp=format((sum(error)-sum(base))*10000/n, ".18f"),
                    equal_simple=sum(error) == sum(base), equal_product=ratio == 1)


def toy():
    row = (Q(1, 10), Q(-1, 10))
    return [compare("two_columns", "exact", [row], PAIR),
            compare("same_in_60_by_16", "exact", [row+(Q(0),)*14]*60, BASKET)]
