"""Приказы по отметкам и предельный сдвиг цен на одном сигнале"""

from dataclasses import dataclass
from math import fsum, isfinite

FEE = 0.001
SHIFT = 0.001
TOL = 1e-10
STOCK_CAP = 0.8
ISSUE_CAP = 0.1


@dataclass(frozen=True)
class Orders:
    buys: tuple[float, ...]
    linked_sales: tuple[float, ...]
    forced_sale: float
    cash_before: float
    stock: float
    largest: float

    @property
    def B(self):
        return fsum(self.buys)

    @property
    def S(self):
        return fsum((*self.linked_sales, self.forced_sale))


@dataclass(frozen=True)
class Constraint:
    name: str
    gap: float
    slope: float

    def threshold(self):
        if self.gap < -TOL:
            raise ValueError("LIMIT_AT_MARKS")
        return min(1.0, max(0.0, self.gap) / self.slope) if self.slope else 1.0

    def margin(self, shift):
        return fsum((self.gap, -self.slope * shift))


def prepare(s, name, mode, method):
    """Положительные суммы приказов в порядке связанного состава и обязательный выход"""
    old, e = s["c"], s["e"]
    v = s["plans"][name, mode][method]["v"]
    if len(old) != len(v) or not all(isfinite(x) and x >= 0 for x in (*old, *v, e)):
        raise ValueError("ORDER_WEIGHTS")
    cash = fsum((1.0, -e, *(-x for x in old)))
    if cash < -TOL:
        raise ValueError("ORDER_CASH")
    changes = tuple(after - before for before, after in zip(old, v, strict=True))
    return Orders(
        tuple(max(x, 0.0) for x in changes), tuple(max(-x, 0.0) for x in changes),
        e, max(cash, 0.0), fsum(v), max(v, default=0.0),
    )


def orders(s, name, mode, method):
    """Локальный вывод для приложения, суммы в долях входящего счета"""
    order = prepare(s, name, mode, method)
    return {
        "buys": order.buys, "linked_sales": order.linked_sales, "forced_sale": order.forced_sale,
        "buy_total": order.B, "sale_total": order.S,
    }


def constraints(order, mode):
    B, S = order.B, order.S
    A0 = fsum((1.0, -FEE * fsum((B, S))))
    loss = fsum(((1 + FEE) * B, (1 - FEE) * S))
    if mode == "delayed":
        cash = Constraint("cash", fsum((order.cash_before, -(1 + FEE) * B)), (1 + FEE) * B)
    elif mode == "available":
        cash = Constraint("cash", fsum((A0, -order.stock)), loss)
    else:
        raise ValueError("PROCEEDS_MODE")
    return (
        cash,
        Constraint("total_weight", fsum((STOCK_CAP * A0, -order.stock)), STOCK_CAP * loss),
        Constraint("issue_weight", fsum((ISSUE_CAP * A0, -order.largest)), ISSUE_CAP * loss),
    )


def limits(s, name, mode, method):
    """Пороги в долях цены для полного исполнения неизменного пакета"""
    cash, total, issue = (item.threshold() for item in constraints(prepare(s, name, mode, method), mode))
    exposure = min(total, issue)
    return {"cash_limit": cash, "exposure_limit": exposure, "joint_limit": min(cash, exposure)}
