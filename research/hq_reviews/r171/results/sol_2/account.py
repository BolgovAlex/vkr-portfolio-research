"""Две очереди покупок и подтверждения при фиксированной цене"""

from dataclasses import dataclass, replace
from fractions import Fraction as Q

from r169.feed import F, ONE, ZERO, require


BUY_PHASES = ("FIRST", "SECOND")


@dataclass(frozen=True)
class Plan:
    before: tuple[Q, ...]
    exiting: Q
    after_sales: tuple[Q, ...]
    target: tuple[Q, ...]
    cash: Q
    gross_sales: Q
    orders: tuple[tuple[tuple[int, Q], ...], ...]

    def __post_init__(self):
        sold = tuple(min(x, z) for x, z in zip(self.before, self.target, strict=True))
        require(
            self.before and min((*self.before, *self.target, self.exiting, self.cash)) >= ZERO
            and self.after_sales == sold and self.cash + self.exiting + sum(self.before) == ONE
            and self.gross_sales == self.exiting + sum(self.before) - sum(sold),
            "Исходный счет",
        )
        require(len(self.orders) == 2, "Две очереди")
        total = list(sold)
        for leg in self.orders:
            seen = set()
            for i, size in leg:
                require(0 <= i < len(total) and i not in seen and size > ZERO, "Поручение")
                seen.add(i)
                total[i] += size
        require(tuple(total) == self.target, "Покупки до цели")


@dataclass(frozen=True)
class Ticket:
    leg: int
    index: int
    size: Q
    filled: Q = ZERO

    @property
    def key(self):
        return self.leg, self.index


@dataclass(frozen=True)
class State:
    positions: tuple[Q, ...]
    cash: Q
    due: Q = ZERO
    fee: Q = ZERO
    phase: str = "SALES"
    cursor: int = 0
    pending: Ticket | None = None

    @property
    def next_action(self):
        if self.pending is not None:
            return "WAIT_REMAINDER" if self.pending.filled else "WAIT_CONFIRMATION"
        return {
            "SALES": "WAIT_SALES",
            "FIRST": "SUBMIT",
            "CREDIT": "WAIT_CREDIT",
            "SECOND": "SUBMIT",
            "DONE": "COMPLETE",
            "CANCELLED": "STOP",
        }[self.phase]


def initial(plan):
    return State(plan.before, plan.cash)


def _checked(state):
    cap = ONE - state.fee
    stock = sum(state.positions, ZERO)
    require(
        state.cash >= ZERO and state.due >= ZERO and cap > ZERO
        and state.cash + state.due + stock == cap,
        "Касса и баланс",
    )
    require(
        min(state.positions) >= ZERO
        and 10 * max(state.positions) <= cap and 5 * stock <= 4 * cap,
        "Лимиты долей",
    )
    return state


def _second(plan, state):
    phase = "SECOND" if plan.orders[1] else "DONE"
    return replace(state, phase=phase, cursor=0)


def _after_first(plan, state):
    if state.due:
        return replace(state, phase="CREDIT", cursor=0)
    return _second(plan, state)


def confirm_sales(plan, state, gross):
    require(state == initial(plan) and gross == plan.gross_sales, "Подтверждение всех продаж")
    sold = _checked(State(
        plan.after_sales, state.cash, (ONE - F) * plan.gross_sales,
        F * plan.gross_sales, phase="FIRST",
    ))
    return sold if plan.orders[0] else _after_first(plan, sold)


def submit(plan, state):
    require(state.next_action == "SUBMIT", "Подача закрыта")
    leg = BUY_PHASES.index(state.phase)
    i, size = plan.orders[leg][state.cursor]
    require((ONE + F) * size <= state.cash, "Оплата из свободной кассы")
    return replace(state, pending=Ticket(leg, i, size))


def _open_ticket(state, key):
    ticket = state.pending
    require(ticket is not None and ticket.key == key, "Открытое поручение")
    return ticket


def confirm(plan, state, key, filled):
    """Подтвердить накопленную долю открытого поручения"""
    ticket = _open_ticket(state, key)
    require(type(filled) in (int, Q) and ticket.filled < filled <= ONE, "Доля исполнения")
    amount = ticket.size * (filled - ticket.filled)
    positions = list(state.positions)
    positions[ticket.index] += amount
    book = _checked(replace(
        state, positions=tuple(positions), cash=state.cash - (ONE + F) * amount,
        fee=state.fee + F * amount,
    ))
    if filled < ONE:
        return replace(book, pending=replace(ticket, filled=filled))
    book = replace(book, pending=None, cursor=state.cursor + 1)
    if book.cursor < len(plan.orders[ticket.leg]):
        return book
    if ticket.leg == 0:
        return _after_first(plan, book)
    return replace(book, phase="DONE")


def cancel(state, key):
    _open_ticket(state, key)
    return replace(state, phase="CANCELLED", pending=None)


def credit(plan, state, amount):
    require(
        state.phase in ("CREDIT", "CANCELLED") and state.due > ZERO and amount == state.due,
        "Полное подтвержденное зачисление",
    )
    book = _checked(replace(state, cash=state.cash + state.due, due=ZERO))
    return _second(plan, book) if state.phase == "CREDIT" else book
