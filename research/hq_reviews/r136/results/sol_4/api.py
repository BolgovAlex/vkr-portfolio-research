"""Границы единого неблагоприятного сдвига цен при сохраненных количествах"""

from dataclasses import dataclass
from math import fsum, isfinite

TOL = 1e-10
STOCK_CAP = 0.8
ISSUE_CAP = 0.1


@dataclass(frozen=True)
class Package:
    buys: float
    sales: float
    fee_rate: float
    stock: float
    largest: float

    @property
    def turnover(self):
        return fsum((self.buys, self.sales))

    @property
    def fee(self):
        return self.fee_rate * self.turnover

    @property
    def execution_slope(self):
        t = self.fee_rate
        return fsum(((1 + t) * self.buys, (1 - t) * self.sales))


@dataclass(frozen=True)
class Bounds:
    cash: float
    total: float
    issue: float

    @property
    def exposure(self):
        return min(self.total, self.issue)

    @property
    def joint(self):
        return min(self.cash, self.exposure)


def package(s, name):
    weights, old = s["weights"][name], s["c"]
    exit_sale, rate = s["e"], s["t"]
    if (
        len(weights) != len(old) or not 0 <= rate < 1
        or not all(isfinite(x) and x >= 0 for x in (*weights, *old, exit_sale))
        or fsum((*old, exit_sale)) > 1 + TOL
    ):
        raise ValueError("SLIPPAGE_INPUT")
    changes = [w - c for w, c in zip(weights, old, strict=True)]
    buys = fsum(x for x in changes if x > 0)
    sales = fsum((exit_sale, *(-x for x in changes if x < 0)))
    return Package(buys, sales, rate, fsum(weights), max(weights, default=0.0))


def bounds(order, *, zero_band=False):
    """Проверить кассу, общую долю акций и максимум по одному выпуску"""
    after_fee = 1 - order.fee
    slope = order.execution_slope
    gaps = (
        (after_fee - order.stock, slope),
        (STOCK_CAP * after_fee - order.stock, STOCK_CAP * slope),
        (ISSUE_CAP * after_fee - order.largest, ISSUE_CAP * slope),
    )
    limits = []
    for gap, loss_rate in gaps:
        if gap < -TOL:
            raise ValueError("SLIPPAGE_INFEASIBLE_AT_MARKS")
        slack = 0.0 if gap < 0 or (zero_band and gap <= TOL) else gap
        limits.append(min(1.0, slack / loss_rate) if loss_rate else 1.0)
    return Bounds(*limits)


def slippage(s, name):
    """Чистая функция контракта, пороги в долях исходной цены"""
    result = bounds(package(s, name))
    return {"cash_limit": result.cash, "exposure_limit": result.exposure, "joint_limit": result.joint}
