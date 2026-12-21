"""Точные локальные границы и воспроизведение общего ряда цен"""

from dataclasses import dataclass
from fractions import Fraction as F

from market import MODELS, RATE, ContractError, Pool


PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
RADII = ("0", "1", "10", "100", "LIMIT")
MODES = ("FULL_CAP", "FREE_CAP")
BPS = 10_000


@dataclass(frozen=True)
class Step:
    capacity: int
    at_close: int
    departure: F


@dataclass(frozen=True)
class Fill:
    qty: int
    filled: int
    walk_usd: F
    gross_usd: F
    fee_usd: F


@dataclass(frozen=True)
class Edge:
    value: F
    step: Step


def width(pool: Pool, radius: str) -> F:
    limit_gap = pool.direction * (pool.limit - pool.close)
    if limit_gap < 0 or min(pool.close, pool.limit) <= 0 or radius not in RADII:
        raise ContractError(pool.key, "цена, лимит или радиус недопустимы")
    return limit_gap if radius == "LIMIT" else min(limit_gap, pool.close * F(int(radius), BPS))


def control_step(pool: Pool, radius: str, mode: str) -> Step:
    if mode not in MODES:
        raise ContractError(pool.key, "неизвестный режим")
    capacity = pool.capacity if mode == "FULL_CAP" else pool.capacity // 2
    return Step(capacity, capacity // 2, width(pool, radius))


def step_prices(pool: Pool, step: Step) -> tuple[F, ...]:
    if not 0 <= step.at_close <= step.capacity <= pool.capacity:
        raise ContractError(pool.key, "недопустимая ступень объема")
    tail = pool.close + pool.direction * step.departure
    return (pool.close,) * step.at_close + (tail,) * (step.capacity - step.at_close)


def replay_prices(pool: Pool, radius: str, prices: tuple[F, ...]) -> dict[str, Fill]:
    if len(prices) > pool.capacity:
        raise ContractError(pool.key, "длина ряда выше максимальной заявки")
    maximum = width(pool, radius)
    previous, gross = F(0), [F(0)]
    for level, price in enumerate(prices, 1):
        departure = pool.direction * (price - pool.close)
        if not previous <= departure <= maximum:
            raise ContractError(pool.key, f"неверные цена или порядок на акции {level}")
        previous = departure
        gross.append(gross[-1] + price)
    fills = {}
    for model in MODELS:
        qty = pool.qty[model]
        filled = min(qty, len(prices))
        value = gross[filled]
        fills[model] = Fill(qty, filled, pool.direction * (value - pool.close * filled), value, RATE * value)
    return fills


def contribution(fills: dict[str, Fill], nav: dict[str, F], pair: tuple[str, str]) -> F:
    left, right = pair
    return BPS * ((fills[right].walk_usd + fills[right].fee_usd) / nav[right]
                  - (fills[left].walk_usd + fills[left].fee_usd) / nav[left])


def extrema(pool: Pool, nav: dict[str, F], pair: tuple[str, str],
            radius: str, mode: str) -> tuple[Edge, Edge]:
    if mode not in MODES:
        raise ContractError(pool.key, "неизвестный режим")
    upper = width(pool, radius)
    left, right = pair
    capacities = (pool.capacity,) if mode == "FULL_CAP" else sorted({0, *pool.qty.values()})
    commission_at_close = RATE * pool.close
    departure_cost = (1 + pool.direction * RATE) * upper
    candidates = []
    for capacity in capacities:
        filled = {model: min(qty, capacity) for model, qty in pool.qty.items()}
        for at_close in sorted({0, capacity, *filled.values()}):
            left_cost = commission_at_close * filled[left] + departure_cost * max(filled[left] - at_close, 0)
            right_cost = commission_at_close * filled[right] + departure_cost * max(filled[right] - at_close, 0)
            value = BPS * (right_cost / nav[right] - left_cost / nav[left])
            candidates.append(Edge(value, Step(capacity, at_close, upper)))
    lower = min(candidates, key=lambda edge: (edge.value, edge.step.capacity, -edge.step.at_close))
    upper_edge = min(candidates, key=lambda edge: (-edge.value, edge.step.capacity, -edge.step.at_close))
    return lower, upper_edge
