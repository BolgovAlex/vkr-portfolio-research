"""Денежный баланс и порог доступности выручки в R137"""

from math import fsum, isfinite


FEE = SHIFT = 0.001
BUY = (1 + SHIFT) * (1 + FEE) - 1
SELL = 1 - (1 - SHIFT) * (1 - FEE)
TOL = 1e-10


def _flows(s, plan):
    old_equity = fsum((*s["c"], s["e"]))
    buys, sales = plan["B"], plan["S"]
    if (not 0 <= old_equity <= 1 + TOL
            or not all(isfinite(x) and x >= 0.0 for x in (buys, sales))):
        raise ValueError("CASH_INPUT")
    before = max(0.0, 1.0 - old_equity)
    return before, (1.0 + BUY) * buys, (1.0 - SELL) * sales


def funding(s, name, mode, method):
    """Все суммы в долях входящего счета H"""
    plan = s["plans"][name, mode][method]
    before, paid, proceeds = _flows(s, plan)
    total = fsum((before, proceeds, -paid))
    pending = proceeds if mode == "delayed" else 0.0
    free = fsum((before, -paid)) if mode == "delayed" else total
    return dict(before=before, paid=paid, pending=pending, free=free, total=total)


def required(s, name):
    """Наименьшая доля чистой выручки для F доступного retain"""
    plan = s["plans"][name, "available"]["retain"]
    before, paid, proceeds = _flows(s, plan)
    gap = fsum((paid, -before))
    if gap <= 0.0:
        return 0.0
    if proceeds == 0.0 or gap > proceeds + TOL:
        return None
    return min(1.0, gap / proceeds)
