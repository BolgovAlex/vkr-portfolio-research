"""Доли немедленной чистой выручки для K и полного номинала J"""

from fractions import Fraction as Q


ZERO = Q(0)
ONE = Q(1)
FEE = Q(1, 1000)


def share_needed(opening, buys, sells):
    gap = max(ZERO, (1 + FEE) * buys - opening)
    net = (1 - FEE) * sells
    if gap > net:
        raise ValueError("FULL_FUNDING")
    return gap / net if gap else ZERO


def unique_full(targets, plan):
    q = plan["q"]
    stock = plan["stock"]
    high = max(q, default=ZERO)
    if not (len(q) == len(targets) and stock == sum(q, ZERO) and high == plan["high"]
            and all(0 <= v <= a for v, a in zip(q, targets, strict=True))
            and min(plan["margins"]) >= 0):
        return False

    # Краевые суммы задают все координаты однозначно
    if stock == 0 or stock == sum(targets, ZERO):
        return True
    n = sum(a > 0 for a in targets)
    return (
        n > 0
        and 2 * FEE * (n - 1) < Q(3, 4) * (1 - FEE)
        and q == tuple(min(a, high) for a in targets)
        and min(plan["margins"][:2]) == 0
    )


def funding(row):
    """Вернуть точные пороги, None для недоказанного порога J или для STOP пары"""
    full = row["plans"][100]
    if full is None:
        return None

    plan = full["best"]
    held = sum(row["c"], row["e"])
    opening = 1 - held
    required_k = share_needed(opening, plan["buys"], plan["sells"])
    required_j = None
    if required_k == 0 or unique_full(row["a"], plan):
        required_j = required_k
    else:
        # При той же сумме акций меньшие покупки ослабляют кассовое ограничение
        keepable = sum((min(a, c) for a, c in zip(row["a"], row["c"], strict=True)), ZERO)
        min_buy = max(ZERO, plan["stock"] - keepable)
        min_sale = held - plan["stock"] + min_buy
        lower = share_needed(opening, min_buy, min_sale)
        if lower == required_k:
            required_j = lower

    half = row["plans"][50]
    return dict(required_k=required_k, required_j=required_j,
                same_half=half["best"]["buys"] == half["simple"]["buys"])
