"""Денежный допуск готовых решений с одного состояния M"""

from math import fsum, isfinite
from typing import NamedTuple


FEE = 0.001
EPS = 1e-10
SIZES = ("E", "HALF")
RULES = ("H", "B", *SIZES)


class Payment(NamedTuple):
    initial: float
    required: float
    proceeds: float

    def permits(self, share):
        return fsum((self.initial, share * self.proceeds, -self.required)) >= -EPS

    def minimum(self):
        if self.permits(0):
            return 0.0
        if not self.permits(1):
            return None
        return min(1.0, (self.required - self.initial) / self.proceeds)


def payments(row):
    """Платежи четырех правил без новых расчетов целей"""
    positions, exit_value = row["c"], row["e"]
    if not all(isfinite(x) and x >= 0 for x in (*positions, exit_value)):
        raise ValueError("OPENING_POSITIONS")
    initial = 1.0 - fsum((*positions, exit_value))
    if initial < -EPS:
        raise ValueError("OPENING_CASH")
    by_size = {}
    for key in SIZES:
        point = row["points"][key]
        buys, sales = point["buys"], point["sales"]
        if not (isfinite(buys) and isfinite(sales) and buys >= 0 and sales >= 0 and sales >= exit_value - EPS):
            raise ValueError("ORDER_TOTALS")
        by_size[key] = Payment(initial, (1 + FEE) * buys, (1 - FEE) * sales)
    return dict(H=by_size[row["choice"]["H"]], B=by_size[row["choice"]["B"]], **by_size)


def funding(rows):
    """Числа пакетов, которым нужна выручка, и общий кассовый допуск B и H"""
    counts = dict.fromkeys((*RULES, "common", "changed"), 0)
    for row in rows:
        ready = {k: p.permits(0) for k, p in payments(row).items()}
        for rule in RULES:
            counts[rule] += not ready[rule]
        counts["common"] += ready["H"] and ready["B"]
        counts["changed"] += ready["H"] != ready["B"]
    return counts
