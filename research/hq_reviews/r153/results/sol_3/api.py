"""Денежный допуск двух готовых структур на общем состоянии M"""

from fractions import Fraction as Q
from math import isfinite
from typing import NamedTuple


ZERO = Q(0)
ONE = Q(1)
FEE = Q(1, 1000)
EPS = Q(1, 10**10)
LEVELS = (0, 25, 50, 75, 100)
ARMS = ("V", "E")


class Payment(NamedTuple):
    opening: Q
    required: Q
    net_sales: Q

    def permits(self, share):
        return self.opening + share * self.net_sales - self.required >= -EPS

    def threshold(self):
        shortage = self.required - self.opening - EPS
        if shortage <= 0:
            return ZERO
        if shortage > self.net_sales:
            return None
        return shortage / self.net_sales


def amount(value):
    """Точное продолжение сохраненной десятичной записи"""
    if not isfinite(value) or value < 0:
        raise ValueError("ORDER_TOTALS")
    return Q(str(value))


def payments(row):
    e = amount(row["e"])
    opening = ONE - sum((amount(x) for x in row["c"]), e)
    if opening < -EPS:
        raise ValueError("OPENING_CASH")
    result = {}
    for arm in ARMS:
        point = row["points"][arm]
        buys, sales = amount(point["buys"]), amount(point["sales"])
        if sales < e - EPS:
            raise ValueError("ORDER_TOTALS")
        result[arm] = Payment(opening, (1 + FEE) * buys, (1 - FEE) * sales)
    return result


def funding(rows):
    """Числа доступных пакетов и общих допусков для пяти уровней выручки"""
    result = {str(pct): dict(V=0, E=0, both=0, active_both=0) for pct in LEVELS}
    for row in rows:
        plans = payments(row)
        for pct in LEVELS:
            rho = Q(pct, 100)
            v = plans["V"].permits(rho)
            e = plans["E"].permits(rho)
            slot = result[str(pct)]
            slot["V"] += v
            slot["E"] += e
            slot["both"] += v and e
            slot["active_both"] += v and e and bool(row["ready"])
    return result
