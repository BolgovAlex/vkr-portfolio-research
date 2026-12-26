"""Полный проход по порогам целочисленного спроса"""

from dataclasses import dataclass
from fractions import Fraction


CENT_TO_MICRO = 10_000
FEE_PER_CENT = 3
MICRO = 1_000_000


@dataclass(frozen=True)
class Order:
    held: int
    change: int
    mark: Fraction
    limit_cents: int
    required_exit: bool = False


@dataclass(frozen=True)
class Fill:
    qty: int
    price_cents: int


@dataclass(frozen=True)
class Book:
    cash: Fraction
    rights: Fraction
    orders: dict[str, Order]


@dataclass(frozen=True)
class State:
    alpha: Fraction
    buy_demand: dict[str, int]
    filled_signed: dict[str, int]
    reserve: Fraction
    cash: Fraction
    sales_due: Fraction
    nav: Fraction
    equity: Fraction
    slack80: Fraction
    slack10: Fraction
    tightest: tuple[str, ...]
    blocking: tuple[str, ...]

    @property
    def admissible(self):
        return not self.blocking

    @property
    def requested_buys(self):
        return sum(self.buy_demand.values())

    @property
    def filled_buys(self):
        return sum(qty for qty in self.filled_signed.values() if qty > 0)


def prefix(levels: tuple[Fill, ...], demand: int) -> tuple[int, int]:
    """Количество и оборот в центах для префикса уже выданных исполнений"""
    filled, gross = 0, 0
    for level in levels:
        taken = min(demand - filled, level.qty)
        filled += taken
        gross += taken * level.price_cents
        if filled == demand:
            break
    return filled, gross


def evaluate(book: Book, slices: dict[str, tuple[Fill, ...]], alpha: Fraction) -> State:
    if not 0 <= alpha <= 1:
        raise ValueError("Множитель должен лежать от 0 до 1")
    demand = {}
    filled = {}
    values = {}
    buy_cents, sale_cents, reserve_cents = 0, 0, 0
    for sid, order in book.orders.items():
        if order.change > 0:
            qty = alpha.numerator * order.change // alpha.denominator
            demand[sid] = qty
            reserve_cents += qty * order.limit_cents
            signed, gross = prefix(slices[sid], qty)
            buy_cents += gross
        elif order.change < 0:
            sold, gross = prefix(slices[sid], -order.change)
            signed = -sold
            sale_cents += gross
        else:
            signed = 0
        filled[sid] = signed
        after = order.held + signed
        if after < 0:
            raise ValueError(f"Отрицательная позиция {sid}")
        values[sid] = after * order.mark

    equity = sum(values.values(), Fraction())
    largest = max(values.values())
    reserve = Fraction(reserve_cents * (CENT_TO_MICRO + FEE_PER_CENT), MICRO)
    cash = book.cash - Fraction(buy_cents * (CENT_TO_MICRO + FEE_PER_CENT), MICRO)
    sales_due = Fraction(sale_cents * (CENT_TO_MICRO - FEE_PER_CENT), MICRO)
    nav = cash + sales_due + book.rights + equity
    slack80, slack10 = nav * 4 / 5 - equity, nav / 10 - largest
    tightest = tuple(sorted(sid for sid, value in values.items() if value == largest))
    blocking = tuple(
        name for name, fails in (("CASH", reserve > book.cash), ("NAV", nav <= 0),
                                 ("80", slack80 < 0), ("10", slack10 < 0)) if fails
    )
    return State(alpha, demand, filled, reserve, cash, sales_due, nav, equity,
                 slack80, slack10, tightest, blocking)


def sweep(book: Book, slices: dict[str, tuple[Fill, ...]]) -> tuple[list[State], list[tuple[int, int]]]:
    """Соседние допустимые состояния образуют связные интервалы"""
    sizes = {order.change for order in book.orders.values() if order.change > 0}
    breakpoints = sorted({Fraction(), Fraction(1)} |
                         {Fraction(k, qty) for qty in sizes for k in range(1, qty)})
    states = [evaluate(book, slices, alpha) for alpha in breakpoints]
    ranges = []
    start = None
    for index, state in enumerate(states):
        if state.admissible and start is None:
            start = index
        elif not state.admissible and start is not None:
            ranges.append((start, index - 1))
            start = None
    if start is not None:
        ranges.append((start, len(states) - 1))
    return states, ranges
