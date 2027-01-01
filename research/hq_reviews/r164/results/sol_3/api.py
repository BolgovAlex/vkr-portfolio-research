"""Денежная последовательность двухэтапной покупки SPLIT"""

from dataclasses import dataclass, replace
from math import fsum, isfinite
from typing import NamedTuple

from r164 import feed


class Stop(ValueError):
    """Нарушение входа или денежного баланса"""


@dataclass(frozen=True)
class CashState:
    after_first: float
    proceeds: float
    deferred: float
    limit_bp: int
    received: float = 0.0
    second_debit: float | None = None

    @property
    def cash(self):
        return fsum((self.after_first, self.received, -(self.second_debit or 0.0)))

    @property
    def outstanding(self):
        return self.proceeds - self.received


class Outcome(NamedTuple):
    state: CashState
    status: str
    shortage: bool


def start(cash, plan, bp):
    """Остаток после первой покупки на подтвержденном пакете продаж"""
    first, proceeds, deferred = (plan[k] for k in ("first", "L", "D"))
    if (
        bp not in feed.BPS
        or not all(isfinite(x) and x >= 0 for x in (cash, first, proceeds, deferred))
        or first - cash > feed.EPS
    ):
        raise Stop("Неверные деньги или первая покупка требует незачисленной выручки")
    return CashState(fsum((cash, -first)), proceeds, deferred, bp)


def second(state, cumulative_receipt, quote_bp):
    """Проводка накопленного подтверждения и проверка второй покупки"""
    if not isfinite(cumulative_receipt) or not state.received <= cumulative_receipt <= state.proceeds:
        raise Stop("Неверная накопленная сумма зачислений")
    if not isfinite(quote_bp) or quote_bp < 0:
        raise Stop("Неверная цена второй покупки")

    posted = replace(state, received=cumulative_receipt)
    if posted.second_debit is not None:
        return Outcome(posted, "COMPLETE", False)
    if posted.deferred <= feed.EPS:
        return Outcome(posted, "NO_SECOND", False)

    payment = (1 + quote_bp / 10000) * posted.deferred
    shortage = fsum((payment, -posted.cash)) > feed.EPS
    if posted.outstanding > 0:
        return Outcome(posted, "STOP_RECEIPT", shortage)
    if quote_bp > posted.limit_bp:
        return Outcome(posted, "STOP_PRICE", shortage)
    if shortage:
        return Outcome(posted, "STOP_CASH", True)
    return Outcome(replace(posted, second_debit=payment), "COMPLETE", False)


def _check_balance(cash, plan, bp, outcomes):
    p, s, first, d = (plan[k] for k in ("P", "S", "first", "D"))
    fee = feed.FEE
    h = fsum((1.0, -cash, -s))
    first_stock = fsum((h, first / (1 + fee)))
    first_nav = fsum((1.0, -fee * s, -fee * first / (1 + fee)))
    if any(abs(x) > feed.EPS for x in (
        plan["L"] - (1 - fee) * s,
        fsum((first, d, -(1 + fee) * p)),
        fsum((h, p, -plan["stock"])),
    )):
        raise Stop("Нарушен баланс исходных номиналов SPLIT")

    for outcome, z in outcomes:
        state = outcome.state
        stock = plan["stock"] if outcome.status == "COMPLETE" else first_stock
        nav = fsum((state.cash, state.outstanding, stock))
        if outcome.status in ("COMPLETE", "NO_SECOND") and state.outstanding == 0:
            expected = fsum((plan["A"], (bp - z) / 10000 * d))
        else:
            expected = first_nav
        if abs(nav - expected) > feed.EPS or state.cash < -feed.EPS:
            raise Stop("Нарушен баланс кассы и требований на одном из этапов")


def evaluate(rows):
    counts, stops = {}, {}
    for book in feed.BOOKS:
        counts[book], stops[book] = {}, {}
        for bp in feed.BPS:
            stats = dict.fromkeys(("delayed", "both", "pending", "no_cash", "half_cash", "full_cash"), 0)
            blocked = dict.fromkeys(("no_receipt", "half_receipt", "no_rule_only", "half_rule_only"), 0)
            for row in rows:
                e = row["books"][book]
                plan = e["plans"][bp]["split"]
                state = start(e["cash"], plan, bp)
                absent = second(state, 0.0, bp)
                half = second(state, state.proceeds / 2, bp)
                full = second(state, state.proceeds, bp)
                at_mark = second(state, state.proceeds, 0)
                _check_balance(e["cash"], plan, bp, ((absent, bp), (half, bp), (full, bp), (at_mark, 0)))
                pending = plan["D"] > feed.EPS
                stats["delayed"] += bool(e["delayed"])
                stats["pending"] += pending
                stats["both"] += pending and plan["first"] > feed.EPS
                stats["no_cash"] += absent.shortage
                stats["half_cash"] += half.shortage
                stats["full_cash"] += full.shortage
                blocked["no_receipt"] += absent.status == "STOP_RECEIPT"
                blocked["half_receipt"] += half.status == "STOP_RECEIPT"
                blocked["no_rule_only"] += absent.status == "STOP_RECEIPT" and not absent.shortage
                blocked["half_rule_only"] += half.status == "STOP_RECEIPT" and not half.shortage
            counts[book][str(bp)], stops[book][str(bp)] = stats, blocked
    return counts, stops


def settlement(rows):
    """Счетчики денежной выполнимости для общей сборки"""
    return evaluate(rows)[0]
