"""Точные границы лимита и разложение издержек Sol 4"""

from dataclasses import dataclass
from fractions import Fraction
from math import ceil

BP = 10_000
CENT_MICRO = 10_000
FEE_BP = 3
CONTROL_BP = (0, 1, 10, 25, 50, 100, 150, 200)
BANDS = (("LT_20", 0, 2000), ("20_TO_50", 2000, 5000),
         ("50_TO_100", 5000, 10000), ("GE_100", 10000, None))


@dataclass(frozen=True)
class Limit:
    last_bp: Fraction | None
    first_bad_cents: int
    allowance_cents: int


def price_limit(close: int, limit: int, quantity: int) -> Limit:
    """Ставка с учетом целого тика и положительности новой цены"""

    if close <= 0 or quantity == 0:
        raise ValueError("Цена и исполненное количество должны быть известны")
    slack = limit - close if quantity > 0 else min(close - limit, close - 1)
    if slack < 0:
        return Limit(None, 0, slack)
    return Limit(Fraction(BP * slack, close), slack + 1, slack)


@dataclass(frozen=True)
class Costs:
    continuous: Fraction = Fraction(0)
    rounded: int = 0
    fee: int = 0
    nominal: int = 0

    @property
    def tick(self) -> Fraction:
        return self.rounded - self.continuous

    @property
    def total(self) -> int:
        return self.rounded + self.fee

    def plus(self, other: "Costs") -> "Costs":
        return Costs(self.continuous + other.continuous, self.rounded + other.rounded,
                     self.fee + other.fee, self.nominal + other.nominal)


def cost(close: int, quantity: int, b: int | Fraction) -> Costs:
    """Арифметика на сохраненном количестве, включая недопустимые цены"""

    if close <= 0 or not quantity or b < 0:
        raise ValueError("Непригодный вход расчета затрат")
    step = ceil(Fraction(close * b, BP))
    return Costs(abs(quantity) * close * Fraction(b), abs(quantity) * step * CENT_MICRO,
                 quantity * step * FEE_BP, abs(quantity) * close * CENT_MICRO)


def aggregate(parts) -> Costs:
    out = Costs()
    for part in parts:
        out = out.plus(part)
    return out


def single_tick(continuous: Fraction) -> int:
    return ceil(continuous / CENT_MICRO) * CENT_MICRO


def fields(costs: Costs) -> dict:
    bp = Fraction(BP * costs.rounded, costs.nominal) if costs.nominal else None
    share = Fraction(costs.tick, costs.rounded) if costs.rounded else None
    once = single_tick(costs.continuous)
    return {
        "exact_price_micro": str(costs.continuous), "tick_extra_micro": str(costs.tick),
        "fee_delta_micro": costs.fee, "total_extra_micro": costs.total,
        "rounded_price_micro": costs.rounded, "nominal_micro": costs.nominal,
        "realized_price_bp": str(bp) if bp is not None else "",
        "rounding_share_q": str(share) if share is not None else "",
        "one_sum_price_micro": once, "one_sum_gap_micro": costs.rounded - once,
    }
