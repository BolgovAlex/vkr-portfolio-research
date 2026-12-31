"""Порог финансирования готового максимума при полной выручке"""

from fractions import Fraction as Q


ZERO = Q(0)
FEE = Q(1, 1000)


def threshold(row):
    """Вернуть минимум чистой выручки и ее долю в чистых продажах"""
    entry = row["plans"][100]
    stop = dict(status="STOP", needed=None, share=None)
    if entry is None:
        return stop

    best = entry["best"]
    opening = 1 - sum(row["c"], row["e"])
    needed = max(ZERO, (1 + FEE) * best["buys"] - opening)
    net_sales = (1 - FEE) * best["sells"]
    if needed > net_sales:
        return stop

    return dict(status="OK", needed=needed, share=needed / net_sales if needed else ZERO)
