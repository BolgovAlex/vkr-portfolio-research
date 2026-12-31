"""Ликвидность защищенного плана при гарантированном погашении выручки"""

from collections import defaultdict
from fractions import Fraction as Q


ZERO = Q(0)
FEE = Q(3, 10_000)


def funding_margin(plan, initial, excluded, available):
    """Доступные деньги после оплаты покупок при заданной доле расчетов"""
    return initial + available * (1 - FEE) * (plan["sells"] - excluded) - (1 + FEE) * plan["buys"]


def funding(row, available_pct, allow_exit):
    """Точный максимум защищенной доли и запас первоначального защищенного плана"""
    if type(available_pct) is not int or available_pct not in (0, 50, 100) or type(allow_exit) is not bool:
        raise ValueError("FUNDING_ARGUMENT")

    guard = row["guard"]
    if guard["status"] == "STOP":
        return dict(status="STOP", scale=None, margin=None)

    plan = guard["plan"]
    cap = plan["scale"]
    initial = 1 - sum(row["c"], ZERO) - row["e"]
    excluded = ZERO if allow_exit else row["e"]
    share = Q(available_pct, 100)
    margin = funding_margin(plan, initial, excluded, share)
    if margin >= 0:
        return dict(status="SAME", scale=cap, margin=margin)

    # На каждом участке знак сделки по выпуску постоянен
    receipts = share * (1 - FEE)
    buy_rate = 1 + FEE
    left = ZERO
    balance = initial + receipts * (sum(row["c"], ZERO) + row["e"] - excluded)
    slope = ZERO
    drops = defaultdict(Q)
    for old, target in zip(row["c"], row["x"], strict=True):
        if not target:
            continue
        if not old:
            slope -= buy_rate * target
            continue
        slope -= receipts * target
        knot = old / target
        if knot < cap:
            drops[knot] += (buy_rate - receipts) * target

    for right in (*sorted(drops), cap):
        right_balance = balance + slope * (right - left)
        if right_balance < 0:
            # При равенстве на начале участка корень может совпасть с его границей
            scale = left - balance / slope
            return dict(status="REDUCE", scale=scale, margin=margin)
        left, balance = right, right_balance
        slope -= drops.get(right, ZERO)
    raise ValueError("FUNDING_INTERSECTION")
