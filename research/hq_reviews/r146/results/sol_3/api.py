"""Денежный предел защищенного плана при комиссии 10 б.п."""

from collections import defaultdict
from fractions import Fraction as Q


ZERO = Q(0)
FEE_BP = 10
FEE = Q(FEE_BP, 10_000)


def funding_margin(plan, opening, excluded, share):
    return opening + share * (1 - FEE) * (plan["sells"] - excluded) - (1 + FEE) * plan["buys"]


def funding_for(row, plan, available_pct, allow_exit):
    if type(available_pct) is not int or available_pct not in (0, 50, 100) or type(allow_exit) is not bool:
        raise ValueError("FUNDING_ARGUMENT")
    if plan is None:
        return dict(status="STOP", scale=None, margin=None)

    cap = plan["scale"]
    held = sum(row["c"], ZERO)
    opening = 1 - held - row["e"]
    excluded = ZERO if allow_exit else row["e"]
    share = Q(available_pct, 100)
    margin = funding_margin(plan, opening, excluded, share)
    if margin >= 0:
        return dict(status="SAME", scale=cap, margin=margin)

    # После каждой смены стороны сделки наклон запаса уменьшается
    receipts = share * (1 - FEE)
    buy_rate = 1 + FEE
    left = ZERO
    balance = opening + receipts * (held + row["e"] - excluded)
    slope = ZERO
    drops = defaultdict(Q)
    for old, x in zip(row["c"], row["x"], strict=True):
        if not x:
            continue
        if not old:
            slope -= buy_rate * x
            continue
        slope -= receipts * x
        knot = old / x
        if knot < cap:
            drops[knot] += (buy_rate - receipts) * x

    for right in (*sorted(drops), cap):
        right_balance = balance + slope * (right - left)
        if right_balance < 0:
            return dict(status="REDUCE", scale=left - balance / slope, margin=margin)
        left, balance = right, right_balance
        slope -= drops.get(right, ZERO)
    raise ValueError("FUNDING_INTERSECTION")


def funding(row, available_pct, allow_exit):
    """Вернуть точную верхнюю долю и запас до дополнительного сокращения"""
    return funding_for(row, row["guard"], available_pct, allow_exit)
