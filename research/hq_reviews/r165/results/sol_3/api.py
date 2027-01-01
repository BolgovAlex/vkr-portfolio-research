"""Денежные проводки целого пакета на условных ценах сигнала R165"""

from dataclasses import dataclass, replace
from fractions import Fraction as Q

from r165 import feed

LIMIT_BP = feed.S * 10_000
FIELDS = ("n", "pending", "both", "half_short", "full_short", "wait_pending")
CHECKS = ("step_full_short_0", "wait_half_short", "wait_full_short_0", "wait_full_short_10")
STATUSES = ("IDLE", "STOP", "EXIT", *feed.USABLE)


@dataclass(frozen=True)
class CashState:
    marks: tuple[Q, ...]
    positions: tuple[int, ...]
    second: tuple[int, ...]
    cash: Q
    receivable: Q
    commission: Q
    receipts: tuple[tuple[str, Q], ...] = ()

    @property
    def nav(self):
        return self.cash + self.receivable + feed.amount(self.marks, self.positions)

    def snapshot(self):
        """Перенос собственного состояния без преобразования дробей к float"""
        return dict(
            marks=[str(mark) for mark in self.marks],
            positions=list(self.positions),
            second=list(self.second),
            cash=str(self.cash),
            receivable=str(self.receivable),
            commission=str(self.commission),
            receipts=[[key, str(amount)] for key, amount in self.receipts],
        )

    @classmethod
    def restore(cls, snapshot):
        """Чтение сохраненной копии, полученной из snapshot"""
        return cls(
            marks=tuple(map(Q, snapshot["marks"])),
            positions=tuple(snapshot["positions"]),
            second=tuple(snapshot["second"]),
            cash=Q(snapshot["cash"]),
            receivable=Q(snapshot["receivable"]),
            commission=Q(snapshot["commission"]),
            receipts=tuple((key, Q(amount)) for key, amount in snapshot["receipts"]),
        )


def start(variant, plan):
    """Провести подтвержденные продажи и полностью оплаченную первую часть"""
    feed.require(plan["ok"], "STOP_PLAN")
    marks = variant["z"]
    sold = variant["e"] + feed.amount(marks, plan["sell"])
    first = feed.amount(marks, plan["first"])
    second = plan["second"]
    positions = tuple(
        old - sold_qty + bought
        for old, sold_qty, bought in zip(
            variant["m"], plan["sell"], plan["first"], strict=True
        )
    )
    state = CashState(
        marks=marks,
        positions=positions,
        second=second,
        cash=variant["cash"] - (1 + feed.F) * first,
        receivable=(1 - feed.F) * sold,
        commission=feed.F * (sold + first),
    )
    feed.require(
        (sold, first, feed.amount(marks, second))
        == (plan["sold"], plan["P1"], plan["P2"])
        and all(q >= 0 for q in positions)
        and tuple(a + b for a, b in zip(positions, second, strict=True)) == plan["q"]
        and state.cash == plan["before"] >= 0
        and state.nav + state.commission == 1,
        "STOP_FIRST_RECONCILIATION",
    )
    return state


def resume(state, *, received=None, receipt_id=None, quote_bp=None):
    """Вернуть состояние и статус после одного подтверждения в учете.

    received=None означает отсутствие новых сведений, 0 означает известную
    задержку. Положительное приращение требует идентификатора проводки.
    """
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
    if type(quote_bp) not in (int, Q) or not 0 <= quote_bp <= LIMIT_BP:
        return state, "STOP_PRICE"

    nominal = feed.amount(state.marks, state.second) * (1 + Q(quote_bp, 10_000))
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


def _probe(variant, plan):
    state = start(variant, plan)
    half = state.receivable / 2
    if plan["P2"]:
        feed.require(half > 0, "STOP_SECOND_WITHOUT_PROCEEDS")
        state, status = resume(state, received=half, receipt_id="half", quote_bp=LIMIT_BP)
        feed.require(status == "WAIT_RECEIPT", "STOP_WAIT_RECONCILIATION")
    half_short = state.cash < plan["P2"] * (1 + feed.F) * (1 + feed.S)
    remainder = state.receivable
    paid = dict(received=remainder, receipt_id="final" if remainder else None)
    failures = []
    for quote_bp in (0, LIMIT_BP):
        close, status = resume(state, quote_bp=quote_bp, **paid)
        saving = plan["P2"] * (1 + feed.F) * (feed.S - Q(quote_bp, 10_000))
        cash = plan["after"] + saving
        feed.require(
            close.receivable == 0
            and (
                (status == "STOP_CASH" and cash < 0)
                or (
                    status == "COMPLETE" and close.positions == plan["q"]
                    and close.cash == cash >= 0 and close.nav == plan["B"] + saving
                )
            ),
            "STOP_SECOND_RECONCILIATION",
        )
        failures.append(status == "STOP_CASH")
    return half_short, *failures


def _groups(fields):
    return {
        book: {
            status: {size: dict.fromkeys(fields, 0) for size in feed.SIZES}
            for status in feed.USABLE
        }
        for book in feed.BOOKS
    }


def audit(rows):
    """Сводки по строкам сигнала, без переноса измененных позиций"""
    result, checks = _groups(FIELDS), _groups(CHECKS)
    coverage = {book: dict.fromkeys(STATUSES, 0) for book in feed.BOOKS}
    for row in rows:
        book, status = row["book"], row["status"]
        coverage[book][status] += 1
        if status not in feed.USABLE:
            continue
        for size in feed.SIZES:
            variant = row["variants"][size]
            step, wait = (variant["plans"][arm] for arm in ("STEP", "WAIT"))
            half_short, short_0, short_10 = _probe(variant, step)
            wait_half, wait_0, wait_10 = _probe(variant, wait)
            group, control = result[book][status][size], checks[book][status][size]
            group["n"] += 1
            group["pending"] += bool(step["P2"])
            group["both"] += bool(step["P1"] and step["P2"])
            group["half_short"] += half_short
            group["full_short"] += short_10
            group["wait_pending"] += bool(wait["P2"])
            control["step_full_short_0"] += short_0
            control["wait_half_short"] += wait_half
            control["wait_full_short_0"] += wait_0
            control["wait_full_short_10"] += wait_10
    return result, checks, coverage


def settlement(rows):
    """Контракт штаба R165"""
    result, _, _ = audit(rows)
    return result
