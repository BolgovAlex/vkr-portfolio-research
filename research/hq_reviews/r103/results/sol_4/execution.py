"""Две учебные бумаги. Цены в центах, денежные суммы в миллионных USD."""

from typing import NamedTuple

MARKS = (1000, 2000)
MICRO_PER_CENT = 10_000
FEE_MICRO_PER_CENT = 3
BUY_MICRO_PER_CENT = MICRO_PER_CENT + FEE_MICRO_PER_CENT
SALE_MICRO_PER_CENT = MICRO_PER_CENT - FEE_MICRO_PER_CENT


class OrderPlan(NamedTuple):
    submitted: tuple[int, int]
    limits: tuple[int, int]
    reserve: int


def _integer(name, value, *, minimum):
    if value is None:
        raise ValueError(f"UNKNOWN {name}")
    if type(value) is not int or value < minimum:
        raise ValueError(f"STOP {name}: ожидается целое число от {minimum}")
    return value


def _pair(name, values, *, minimum):
    if values is None:
        raise ValueError(f"UNKNOWN {name}")
    if type(values) is not tuple or len(values) != 2:
        raise ValueError(f"STOP {name}: ожидается кортеж A, B")
    return (
        _integer(f"{name}[A]", values[0], minimum=minimum),
        _integer(f"{name}[B]", values[1], minimum=minimum),
    )


def band_distances(*, band_bp=10, band_cents=None):
    """Целое неблагоприятное расстояние в центах для каждой отметки."""
    if band_cents is not None:
        distance = _integer("band_cents", band_cents, minimum=0)
        if distance >= min(MARKS):
            raise ValueError("STOP band_cents: нижний лимит должен быть положительным")
        return distance, distance
    bp = _integer("band_bp", band_bp, minimum=0)
    if bp >= 10_000:
        raise ValueError("STOP band_bp: нижний лимит должен быть положительным")
    return MARKS[0] * bp // 10_000, MARKS[1] * bp // 10_000


def prepare_orders(old, target, cash, *, band_bp=10, band_cents=None):
    """Зафиксировать заявки и резерв до чтения возможных цен исполнения."""
    a_old, b_old = _pair("old", old, minimum=0)
    a_target, b_target = _pair("target", target, minimum=0)
    cash = _integer("cash", cash, minimum=0)
    distances = band_distances(band_bp=band_bp, band_cents=band_cents)
    remaining = cash
    submitted = []
    limits = []
    for mark, distance, delta in zip(MARKS, distances, (a_target - a_old, b_target - b_old), strict=True):
        if delta > 0:
            limit = mark + distance
            unit_reserve = limit * BUY_MICRO_PER_CENT
            quantity = min(delta, remaining // unit_reserve)
            remaining -= quantity * unit_reserve
        elif delta < 0:
            limit = mark - distance
            quantity = delta
        else:
            limit = mark
            quantity = 0
        submitted.append(quantity)
        limits.append(limit)
    return OrderPlan((submitted[0], submitted[1]), (limits[0], limits[1]), cash - remaining)


def settle_orders(plan, prices):
    """Исполнить уже зафиксированные заявки, без перераспределения резерва."""
    prices = _pair("prices", prices, minimum=1)
    filled = []
    bought = sold = 0
    for quantity, limit, price in zip(plan.submitted, plan.limits, prices, strict=True):
        execution = 0
        if quantity > 0 and price <= limit:
            execution = quantity
            bought += price * quantity
        elif quantity < 0 and price >= limit:
            execution = quantity
            sold -= price * quantity
        filled.append(execution)
    return {
        "submitted": plan.submitted,
        "filled": (filled[0], filled[1]),
        "reserve": plan.reserve,
        "paid": bought * BUY_MICRO_PER_CENT,
        "sale": sold * SALE_MICRO_PER_CENT,
        "fee": (bought + sold) * FEE_MICRO_PER_CENT,
    }


def fill(old, target, cash, prices):
    """Точный интерфейс R103 для учебного счета."""
    plan = prepare_orders(old, target, cash)
    return settle_orders(plan, prices)
