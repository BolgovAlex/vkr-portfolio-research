"""Конечные позиции на заданных искусственных ценах"""

from dataclasses import dataclass
from fractions import Fraction

from research.hq_reviews.r20.results.sol_1.run import FEE_FACTOR
from research.hq_reviews.r26.results.sol_2.month_ledger import text
from research.hq_reviews.r29.results.sol_1.sources import require


SCOPE = "SYNTHETIC_ONLY"
CASE_SIDES = {
    "MARK": (-1, 1),
    "TOUCH": (-1, 1),
    "NONE": (),
    "BUY_ONLY": (1,),
    "SELL_ONLY": (-1,),
}
COMMISSION = FEE_FACTOR - 1


@dataclass(frozen=True)
class Ticket:
    held: int
    change: int
    mark: Fraction
    active: bool


def usd(amount: Fraction) -> str:
    value = text(amount)
    if "/" in value:
        raise ValueError("Точную цену или сумму нельзя представить конечной десятичной дробью")
    return value


def project_case(model: str, case: str, nav_before: Fraction,
                 tickets: dict[str, Ticket], close_cents: dict[str, int]):
    """Расчет от исходных позиций для одного теста без проводок по счету"""
    key = model, case
    require(case in CASE_SIDES and bool(tickets), key, "ожидается непустая книга и искусственный случай")
    sides = CASE_SIDES[case]
    positions, failed_exits = [], []
    values: dict[str, Fraction] = {}
    mark_delta, turnover = Fraction(), Fraction()
    for security_id, ticket in sorted(tickets.items()):
        issue = *key, security_id
        cents = close_cents.get(security_id)
        if cents is None:
            require(ticket.held == ticket.change == 0, issue, "пропущена цена остатка или изменения", "UNKNOWN")
        else:
            require(type(cents) is int and cents > 0, issue, "цена должна быть целым положительным числом центов")
        price = Fraction(cents or 0, 100)
        direction = (ticket.change > 0) - (ticket.change < 0)
        filled = ticket.change if direction in sides else 0
        after = ticket.held + filled
        require(ticket.held >= 0 and ticket.held + ticket.change >= 0 and after >= 0,
                issue, "отрицательная позиция")
        value = after * price
        values[security_id] = value
        mark_delta += ticket.held * (price - ticket.mark)
        turnover += abs(filled) * price
        row = dict(case=case, model=model, security_id=security_id, held=ticket.held,
                   filled_signed=filled, after=after, value_usd=usd(value), scope=SCOPE)
        positions.append(row)
        if not ticket.active and after > 0:
            failed_exits.append(row)

    nav = nav_before + mark_delta - COMMISSION * turnover
    equity, largest = sum(values.values(), Fraction()), max(values.values())
    tightest = "|".join(sid for sid, value in values.items() if value == largest)
    limits = dict(case=case, model=model, nav_usd=usd(nav), equity_usd=usd(equity),
                  slack80_usd=usd(4 * nav / 5 - equity), slack10_usd=usd(nav / 10 - largest),
                  tightest=tightest, scope=SCOPE)
    return positions, limits, failed_exits
