"""Денежный порог покупки при фиксированных номиналах сделки"""

from math import fsum, isfinite


EPS = 1e-10


def _nominals(row, arm):
    c, e = row["c"], row["e"]
    target = row["goals"][arm]
    changes = tuple(q - a for a, q in zip(c, target, strict=True))
    buy = fsum(max(0.0, d) for d in changes)
    sell = fsum((e, *(max(0.0, -d) for d in changes)))
    initial = fsum((1.0, -e, *(-a for a in c)))
    return initial, buy, sell


def cash(row, arm, fee, slip):
    """Суммы в долях входящего счета, fraction в долях чистой выручки"""
    if not all(isfinite(x) and 0.0 <= x < 1.0 for x in (fee, slip)):
        raise ValueError("RATE")
    initial, buy, sell = _nominals(row, arm)
    if initial < -EPS:
        raise ValueError("OPENING_CASH")
    required = (1.0 + slip) * (1.0 + fee) * buy
    proceeds = (1.0 - slip) * (1.0 - fee) * sell
    gap = fsum((required, -initial))
    if gap <= 0.0:
        fraction = 0.0
    elif proceeds == 0.0 or gap > proceeds:
        fraction = None
    else:
        fraction = gap / proceeds
    return dict(initial=initial, required=required, proceeds=proceeds, fraction=fraction)
