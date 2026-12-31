"""Денежный максимум на двух заданных семействах защищенных планов"""

from collections import defaultdict
from fractions import Fraction as Q
from typing import NamedTuple


ZERO = Q(0)
ONE = Q(1)
FEE = Q(1, 1000)
MODES = ("clip", "ray")


class Funded(NamedTuple):
    q: tuple[Q, ...]
    margin: Q
    parameter: Q


def coordinates(target, mode, parameter):
    if mode == "clip":
        return tuple(min(x, parameter) for x in target)
    return tuple(parameter * x for x in target)


def speeds_and_cap(target, mode):
    if mode == "clip":
        return (ONE,) * len(target), max(target, default=ZERO)
    return target, ONE


def bound(row, plan, mode, share):
    target = plan["q"]
    speed, cap = speeds_and_cap(target, mode)
    opening = 1 - sum(row["c"], ZERO) - row["e"]
    receipts = share * (1 - FEE)
    buy_rate = 1 + FEE
    margin = opening + receipts * plan["sells"] - buy_rate * plan["buys"]
    if margin >= 0:
        return Funded(target, margin, cap)

    # Узлы отмечают смену стороны или насыщение позиции
    balance = opening + receipts * (1 - opening)
    slope = ZERO
    jumps = defaultdict(Q)
    for old, goal, step in zip(row["c"], target, speed, strict=True):
        if not goal:
            continue
        slope -= (receipts if old else buy_rate) * step
        if 0 < old < goal:
            jumps[old / step] -= (buy_rate - receipts) * step
        saturation = goal / step
        if saturation < cap:
            jumps[saturation] += (buy_rate if old < goal else receipts) * step

    left = ZERO
    for right in (*sorted(jumps), cap):
        right_balance = balance + slope * (right - left)
        if right_balance < 0:
            limit = left - balance / slope
            return Funded(coordinates(target, mode, limit), ZERO, limit)
        left, balance = right, right_balance
        slope += jumps.get(right, ZERO)
    raise ValueError("FUNDING_INTERSECTION")


def funded_vectors(row, available_pct):
    if type(available_pct) is not int or available_pct not in (0, 50, 100):
        raise ValueError("AVAILABLE_PCT")
    if row["status"] == "STOP":
        return None
    share = Q(available_pct, 100)
    return {mode: bound(row, row[mode], mode, share) for mode in MODES}


def funding(row, available_pct):
    """Вернуть точные вложения и расходуемую кассу после покупки"""
    result = dict(status=row["status"], clip_stock=None, ray_stock=None, clip_margin=None, ray_margin=None)
    vectors = funded_vectors(row, available_pct)
    if vectors is not None:
        for mode, answer in vectors.items():
            result[f"{mode}_stock"] = sum(answer.q, ZERO)
            result[f"{mode}_margin"] = answer.margin
    return result
