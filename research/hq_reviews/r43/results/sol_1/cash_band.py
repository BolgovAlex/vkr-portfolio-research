"""Точный интервал кассы для фиксированного вектора целых изменений"""

from dataclasses import dataclass
from fractions import Fraction
from math import ceil, floor

from research.hq_reviews.r20.results.sol_1.run import FEE_FACTOR, RawOrder


MICRO = 1_000_000


@dataclass(frozen=True)
class CashBand:
    full_reserve: Fraction
    lower: Fraction
    upper: Fraction | None
    by_purchase: dict[str, tuple[Fraction, Fraction | None]]

    def contains(self, cash: Fraction) -> bool:
        return self.lower <= cash and (self.upper is None or cash < self.upper)


@dataclass(frozen=True)
class MicroSteps:
    safe_decrease: int
    first_decrease: int | None
    safe_increase: int | None
    first_increase: int | None


def unit_reserve(order: RawOrder) -> Fraction:
    return Fraction(order.limit_cents, 100) * FEE_FACTOR


def reserve(orders: dict[str, RawOrder], changes: dict[str, int]) -> Fraction:
    return sum((qty * unit_reserve(orders[sid]) for sid, qty in changes.items() if qty > 0), Fraction())


def scale_at(cash: Fraction, full_reserve: Fraction) -> Fraction:
    if cash < 0:
        raise ValueError("Касса должна быть неотрицательной")
    return min(Fraction(1), cash / full_reserve) if full_reserve else Fraction(1)


def quantities_at(orders: dict[str, RawOrder], full_reserve: Fraction, cash: Fraction) -> dict[str, int]:
    scale = scale_at(cash, full_reserve)
    return {sid: floor(order.shares * scale) if order.shares > 0 else order.shares
            for sid, order in orders.items()}


def cash_band(orders: dict[str, RawOrder], changes: dict[str, int]) -> CashBand:
    if orders.keys() != changes.keys():
        raise ValueError("Состав исходных строк и изменений отличается")
    full = reserve(orders, {sid: order.shares for sid, order in orders.items()})
    ranges = {}
    for sid, order in orders.items():
        q, sent = order.shares, changes[sid]
        if q <= 0:
            if sent != q:
                raise ValueError(f"Изменилась строка без покупки {sid}")
            continue
        if not 0 <= sent <= q or order.limit_cents <= 0:
            raise ValueError(f"Некорректная покупка {sid}")
        ranges[sid] = (full * sent / q, full * (sent + 1) / q if sent < q else None)

    lower = max((lo for lo, _ in ranges.values()), default=Fraction())
    upper = min((hi for _, hi in ranges.values() if hi is not None), default=None)
    if upper is not None and lower >= upper:
        raise ValueError("У изменений нет общего интервала кассы")
    return CashBand(full, lower, upper, ranges)


def just_below_lower(orders: dict[str, RawOrder], band: CashBand) -> dict[str, int] | None:
    if band.lower == 0:
        return None
    scale = scale_at(band.lower, band.full_reserve)
    return {sid: ceil(order.shares * scale) - 1 if order.shares > 0 else order.shares
            for sid, order in orders.items()}


def micro_steps(cash: Fraction, band: CashBand) -> MicroSteps:
    if not band.contains(cash):
        raise ValueError("Исходная касса вне интервала")
    safe_decrease = floor((cash - band.lower) * MICRO)
    step = safe_decrease + 1
    first_decrease = step if cash >= Fraction(step, MICRO) else None
    if band.upper is None:
        return MicroSteps(safe_decrease, first_decrease, None, None)
    first_increase = ceil((band.upper - cash) * MICRO)
    return MicroSteps(safe_decrease, first_decrease, first_increase - 1, first_increase)
