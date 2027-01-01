"""Денежные границы фиксированного пакета R166"""

from dataclasses import dataclass, replace
from fractions import Fraction as Q

from r166 import feed

LIMIT_BP = feed.S * 10_000
CASH_FLOOR = 1 - feed.STOCK
FIELDS = ("n", "passed", "actions", "buys", "pending", "half_short", "full_short")
CHECKS = ("cash20", "cash20_touch")


def _price_ok(quote_bp):
    return type(quote_bp) in (int, Q) and 0 <= quote_bp <= LIMIT_BP


@dataclass(frozen=True)
class CashBounds:
    opening: tuple[Q, Q]
    after_first: tuple[Q, Q]
    half_credit: tuple[Q, Q]
    full_credit: tuple[Q, Q]
    after_second: tuple[Q, Q]
    capital: tuple[Q, Q]
    debit2: Q


def cash_bounds(row, plan, bp, *, quote_bp=LIMIT_BP):
    """Точные диапазоны кассы и конечного капитала в долях входящего счета"""
    feed.require(type(bp) is int and 0 <= bp <= 10_000, "STOP_STRESS")
    feed.require(_price_ok(quote_bp), "STOP_PRICE")
    U = row["U"]
    first = row["cash"] - (1 + feed.F) * plan["P1"]
    credit = (1 - feed.F) * plan["sold"]
    bill = (1 + feed.F) * (1 + Q(quote_bp, 10_000)) * plan["P2"]
    final = first + credit - bill
    base = final + plan["K"] + U
    saving = (1 + feed.F) * (feed.S - Q(quote_bp, 10_000)) * plan["P2"]
    feed.require(
        first == plan["before"]
        and final == plan["after"] + saving and base == plan["B"] + saving,
        "STOP_CASH_RECONCILIATION",
    )
    stress = U * Q(bp, 10_000)
    return CashBounds(
        opening=(row["cash"], row["cash"] + U),
        after_first=(first, first + U),
        half_credit=(first + credit / 2, first + credit / 2 + U),
        full_credit=(first + credit, first + credit + U),
        after_second=(final, final + U),
        capital=(base - stress, base + stress),
        debit2=bill,
    )


@dataclass(frozen=True)
class CashState:
    marks: tuple[Q, ...]
    positions: tuple[int, ...]
    frozen: tuple[Q, ...]
    second: tuple[int, ...]
    cash: Q
    receivable: Q
    commission: Q
    receipts: tuple[tuple[str, Q], ...] = ()

    def nav(self, shifts=None):
        value = sum(self.frozen, Q(0)) if shifts is None else sum(
            (u * (1 + r) for u, r in zip(self.frozen, shifts, strict=True)), Q(0)
        )
        return self.cash + self.receivable + value + feed.amount(self.marks, self.positions)


def start(row, plan, *, mode, bp, nominals):
    """Учебная проводка подтвержденных продаж и первой оплаты при заданных u"""
    feed.require(not feed.failures(row, plan, mode, bp), "STOP_PLAN")
    frozen = tuple(nominals)
    feed.require(
        len(frozen) == len(row["frozen"])
        and all(
            type(u) in (int, Q) and 0 <= u <= c
            for u, (c, _) in zip(frozen, row["frozen"], strict=True)
        ),
        "STOP_FROZEN_BOUNDS",
    )
    marks = row["z"]
    sold = row["e"] + feed.amount(marks, plan["sell"])
    first = feed.amount(marks, plan["first"])
    positions = tuple(
        old - sale + buy
        for old, sale, buy in zip(row["m"], plan["sell"], plan["first"], strict=True)
    )
    state = CashState(
        marks=marks,
        positions=positions,
        frozen=tuple(map(Q, frozen)),
        second=plan["second"],
        cash=row["cash"] + row["U"] - sum(frozen) - (1 + feed.F) * first,
        receivable=(1 - feed.F) * sold,
        commission=feed.F * (sold + first),
    )
    feed.require(
        state.cash >= 0 and state.nav() + state.commission == 1
        and (sold, first) == (plan["sold"], plan["P1"]),
        "STOP_FIRST_RECONCILIATION",
    )
    return state


def resume(state, *, received=None, receipt_id=None, quote_bp=None):
    """Принять подтвержденное поступление и проверить возможность второй оплаты"""
    if received is not None and (type(received) not in (int, Q) or received < 0):
        return state, "STOP_RECEIPT"
    if received:
        if not isinstance(receipt_id, str) or not receipt_id:
            return state, "STOP_RECEIPT"
        previous = dict(state.receipts).get(receipt_id)
        if previous is not None:
            if previous != received:
                return state, "STOP_RECEIPT"
        elif received > state.receivable:
            return state, "STOP_RECEIPT"
        else:
            state = replace(
                state,
                cash=state.cash + received,
                receivable=state.receivable - received,
                receipts=(*state.receipts, (receipt_id, Q(received))),
            )
    elif receipt_id is not None:
        return state, "STOP_RECEIPT"

    if state.receivable:
        return state, "UNKNOWN_RECEIPT" if received is None else "WAIT_RECEIPT"
    if not any(state.second):
        return state, "COMPLETE"
    if quote_bp is None:
        return state, "UNKNOWN_PRICE"
    if not _price_ok(quote_bp):
        return state, "STOP_PRICE"

    nominal = (1 + Q(quote_bp, 10_000)) * feed.amount(state.marks, state.second)
    fee = feed.F * nominal
    if state.cash < nominal + fee:
        return state, "STOP_CASH"
    return replace(
        state,
        positions=tuple(a + b for a, b in zip(state.positions, state.second, strict=True)),
        second=(0,) * len(state.second),
        cash=state.cash - nominal - fee,
        commission=state.commission + fee,
    ), "COMPLETE"


def _groups(fields):
    return {
        book: {
            mode: {str(bp): dict.fromkeys(fields, 0) for bp in feed.BPS}
            for mode in feed.MODES
        }
        for book in feed.BOOKS
    }


def audit(rows):
    result, checks = _groups(FIELDS), _groups(CHECKS)
    for row in rows:
        book = row["book"]
        plan = row["plans"][feed.PRIMARY]
        for bp in feed.BPS:
            bounds = cash_bounds(row, plan, bp)
            min_cash = bounds.after_second[0]
            guarantee20 = CASH_FLOOR * bounds.capital[1]
            target = feed.failures(row, plan, "TARGET", bp)
            limit = feed.failures(row, plan, "LIMIT", bp)
            feed.require(bool(target) or not limit, "STOP_MODE_ORDER")
            for mode, failed in (("TARGET", target), ("LIMIT", limit)):
                feed.require(("stocks" in failed) == (min_cash < guarantee20), "STOP_STOCK_CASH")
                group = result[book][mode][str(bp)]
                group["n"] += 1
                if failed:
                    continue
                group["passed"] += 1
                group["actions"] += bool(plan["action"])
                if not plan["P"]:
                    continue
                group["buys"] += 1
                check = checks[book][mode][str(bp)]
                check["cash20"] += min_cash >= guarantee20
                check["cash20_touch"] += min_cash == guarantee20
                if plan["P2"]:
                    group["pending"] += 1
                    group["half_short"] += bounds.half_credit[0] < bounds.debit2
                    group["full_short"] += bounds.full_credit[0] < bounds.debit2
    return result, checks


def cash(rows):
    """Контракт штаба R166"""
    result, _ = audit(rows)
    return result
