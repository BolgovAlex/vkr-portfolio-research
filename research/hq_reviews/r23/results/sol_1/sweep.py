"""Немедленная лимитная заявка на одном видимом снимке"""

from dataclasses import dataclass
from fractions import Fraction


FILL_FIELDS = ("case_id", "status", "visible_shares", "unfilled_visible", "gross_usd", "fee_usd",
               "vwap_usd", "reason")
PRICE_UNITS = 10_000
FEE_RATE = Fraction(3, 10_000)


@dataclass(frozen=True)
class Level:
    level: int
    price_1e4: int
    available_shares: int
    taken_shares: int
    remaining_shares: int
    action: str


def unavailable(order, reason):
    return {
        "case_id": order.case_id, "status": "UNKNOWN", "visible_shares": None,
        "unfilled_visible": None, "gross_usd": None, "fee_usd": None, "vwap_usd": None, "reason": reason,
    }, []


def execute(order, signal, arrival):
    if signal is None or signal.status != "OK" or order.limit_1e4 is None:
        return unavailable(order, "SIGNAL")
    if arrival is None or arrival.status != "OK":
        return unavailable(order, "ARRIVAL")
    if order.side not in ("BUY", "SELL"):
        raise ValueError(f"{order.case_id}: неизвестная сторона")

    levels = arrival.asks if order.side == "BUY" else arrival.bids
    if not levels:
        return unavailable(order, "ARRIVAL")
    direction = 1 if order.side == "BUY" else -1
    remaining, cash_units = order.shares, 0
    visited = []
    outside = False
    for level, (price, available) in enumerate(levels, 1):
        if direction * (price - order.limit_1e4) > 0:
            visited.append(Level(level, price, available, 0, remaining, "LIMIT"))
            outside = True
            break
        taken = min(available, remaining)
        remaining -= taken
        cash_units += taken * price
        visited.append(Level(level, price, available, taken, remaining, "TAKE"))
        if remaining == 0:
            break

    visible = order.shares - remaining
    reason = ""
    if remaining == 0:
        status = "FULL"
    elif outside or levels[-1][0] == order.limit_1e4:
        status = "PARTIAL" if visible else "REJECT"
    else:
        status, reason = "UNKNOWN", "DEPTH"
    gross = Fraction(cash_units, PRICE_UNITS)
    return {
        "case_id": order.case_id, "status": status, "visible_shares": visible,
        "unfilled_visible": remaining, "gross_usd": gross, "fee_usd": gross * FEE_RATE,
        "vwap_usd": gross / visible if visible else None, "reason": reason,
    }, visited
