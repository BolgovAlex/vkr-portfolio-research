"""Две покупки и зачисление выручки по фиксированному пакету R170"""

from dataclasses import dataclass, replace
from fractions import Fraction as Q

from r170 import feed

ADMITTED = ("PROP", "ALLOC")
CREDIT = (0, 25, 50, 75, 100)


@dataclass(frozen=True)
class CashState:
    positions: tuple[Q, ...]
    remaining: tuple[Q, ...]
    cash: Q
    due: Q
    fee: Q
    receipts: tuple[tuple[str, Q], ...] = ()

    @property
    def nav(self):
        return self.cash + self.due + sum(self.positions, feed.ZERO)

    @property
    def debit(self):
        return (1 + feed.F) * sum(self.remaining, feed.ZERO)

    @property
    def required_receipt(self):
        return max(feed.ZERO, self.debit - self.cash)


def _buy(state, quantities):
    feed.require(
        len(quantities) == len(state.remaining)
        and all(0 <= q <= r for q, r in zip(quantities, state.remaining, strict=True)),
        "STOP_DIRECTION",
    )
    nominal = sum(quantities, feed.ZERO)
    fee = feed.F * nominal
    feed.require(nominal + fee <= state.cash, "STOP_CASH")
    return replace(
        state,
        positions=feed.add(state.positions, quantities),
        remaining=tuple(r - q for q, r in zip(quantities, state.remaining, strict=True)),
        cash=state.cash - nominal - fee,
        fee=state.fee + fee,
    )


def receive(state, receipt_id, amount):
    """Учесть только подтвержденное приращение выручки"""
    feed.require(
        isinstance(receipt_id, str) and receipt_id
        and type(amount) in (int, Q) and amount > 0,
        "STOP_RECEIPT",
    )
    previous = dict(state.receipts).get(receipt_id)
    if previous is not None:
        feed.require(previous == amount, "STOP_RECEIPT")
        return state
    feed.require(amount <= state.due, "STOP_RECEIPT")
    return replace(
        state,
        cash=state.cash + amount,
        due=state.due - amount,
        receipts=(*state.receipts, (receipt_id, Q(amount))),
    )


def finish(state):
    """Второй пакет по правилу R170 после подтверждения всей выручки"""
    if state.due:
        return state, "WAIT_RECEIPT"
    if not any(state.remaining):
        return state, "COMPLETE"
    if state.debit > state.cash:
        return state, "STOP_CASH"
    return _buy(state, state.remaining), "COMPLETE"


def stages(book, paths):
    """Точные состояния после продаж, первой и второй оплаты в модели"""
    feed.require(book["status"] in ADMITTED, "STOP_PLAN")
    c, e, z, p = (book[key] for key in ("c", "e", "z", "chosen"))
    h = tuple(min(old, goal) for old, goal in zip(c, z, strict=True))
    d = tuple(goal - old for goal, old in zip(z, h, strict=True))
    C, S = 1 - e - sum(c, feed.ZERO), e + sum(c, feed.ZERO) - sum(h, feed.ZERO)
    P = sum(d, feed.ZERO)
    U = sum(p, feed.ZERO)
    feed.require(
        (h, d, C, S, P, U) == tuple(book[key] for key in ("h", "d", "C", "S", "P", "U"))
        and C >= 0 and U == min(P, C / (1 + feed.F)),
        "STOP_PLAN_BALANCE",
    )
    sold = CashState(h, d, C, (1 - feed.F) * S, feed.F * S)
    first = _buy(sold, p)
    reference = feed.partial(book, p)
    feed.require(
        sold.nav == 1 - sold.fee
        and (first.positions, first.cash, first.due, first.fee, first.nav)
        == tuple(reference[key] for key in ("y", "cash", "due", "fee", "cap"))
        and first.required_receipt == max(feed.ZERO, (1 + feed.F) * P - C),
        "STOP_FIRST_BALANCE",
    )
    feed.require(feed.risk(paths, first.positions) + first.fee <= feed.BUDGET, "STOP_FIRST_RISK")

    credited = receive(first, "full", first.due) if first.due else first
    final, status = finish(credited)
    target = feed.partial(book, d)
    feed.require(
        status == "COMPLETE" and final.positions == z and final.due == 0
        and final.fee == feed.F * (S + P)
        and final.cash == target["final_cash"] >= 0 and final.nav == target["cap"]
        and book["target_risk"] <= feed.BUDGET,
        "STOP_FINAL_BALANCE",
    )
    return sold, first, final


def settle(rows):
    """Публичные счетчики доступа, точные номиналы остаются в памяти"""
    result = {
        key: dict(
            active=0, prop=0, alloc=0, stop=0, unknown=0, staged=0,
            no_buy=0, full_now=0, wait_all=0, credit={str(pct): 0 for pct in CREDIT},
            requires_all=0,
        )
        for key in feed.BOOKS
    }
    for row in rows:
        if not row["ready"]:
            continue
        for key in feed.BOOKS:
            book = row["books"][key]
            status = book["status"]
            group = result[key]
            group["active"] += 1
            group[status.lower()] += 1
            if status not in ADMITTED:
                continue
            _, first, _ = stages(book, row["paths"])
            U, P = book["U"], book["P"]
            if not P:
                group["no_buy"] += 1
            elif U == P:
                group["full_now"] += 1
            else:
                group["staged" if U else "wait_all"] += 1
                needed = first.required_receipt
                group["requires_all"] += needed == first.due
                for pct in CREDIT:
                    group["credit"][str(pct)] += Q(pct, 100) * first.due >= needed
    return result
