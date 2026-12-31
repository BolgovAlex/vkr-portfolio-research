"""Денежный баланс целого пакета по условным ценам"""

from dataclasses import dataclass
from fractions import Fraction
from sys import modules


V = 100_000
ZERO = Fraction(0)
FEE = SHIFT = Fraction(1, 1000)
BUY = Fraction(2001, 1_000_000)
SELL = Fraction(1999, 1_000_000)


@dataclass(frozen=True)
class Settlement:
    balance: dict
    forced_pending: Fraction
    rounding_release: Fraction
    gross_buy: Fraction
    gross_sale: Fraction
    share_trade: bool
    capped: bool


def _simple(c, e, w):
    shared = modules.get("r138.feed")
    if shared is not None:
        return shared.simple(c, e, w, exact=True)["v"]

    # Автономный вызов на вымышленном входе без загрузки календаря
    q = e + sum(c, ZERO)
    buy_max = sum((max(ZERO, y - x) for x, y in zip(c, w, strict=True)), ZERO)
    estimate = 1 - BUY * buy_max - SELL * q
    if not 0 <= estimate <= 1:
        raise ValueError("SIMPLE_RESERVE")
    limits = tuple(min(y, estimate / 10) for y in w)
    held = tuple(min(x, y) for x, y in zip(c, limits, strict=True))
    held_total = sum(held, ZERO)
    cap = Fraction(4, 5) * estimate
    if held_total > cap:
        return tuple(x * cap / held_total for x in held)
    room = sum(limits, ZERO) - held_total
    if room == 0:
        return held
    purchase = min(room, cap - held_total, (1 - q) / (1 + BUY))
    return tuple(x + purchase * (y - x) / room for x, y in zip(held, limits, strict=True))


def _settlement(u, variant):
    if variant not in ("naive", "safe"):
        raise ValueError("VARIANT")
    c = tuple(Fraction(str(x)) for x in u["c"])
    w = tuple(Fraction(str(x)) for x in u["w"])
    e = Fraction(str(u["e"]))
    prices = u["prices"]
    if (len(c) != len(w) or len(c) != len(prices)
            or not all(0 <= x <= 1 for x in (*c, *w, e)) or e + sum(c, ZERO) > 1):
        raise ValueError("INPUT_STOCK")

    marks = []
    for old, goal, price in zip(c, w, prices, strict=True):
        if old == 0 and goal == 0:
            marks.append(ZERO)
            continue
        if price is None:
            return None
        exact_price = Fraction(str(price))
        if exact_price <= 0:
            return None
        marks.append(exact_price)

    initial = tuple(x * V // p if p else 0 for x, p in zip(c, marks, strict=True))
    initial_value = tuple(q * p for q, p in zip(initial, marks, strict=True))
    c_new = tuple(x / V for x in initial_value)
    if variant == "safe":
        target = _simple(c_new, e, w)
    else:
        target = tuple(Fraction(str(x)) for x in u["v"])
    if not all(0 <= x <= limit for x, limit in zip(target, w, strict=True)):
        raise ValueError("TARGET_STOCK")

    final = tuple(x * V // p if p else 0 for x, p in zip(target, marks, strict=True))
    final_value = tuple(q * p for q, p in zip(final, marks, strict=True))
    changes = tuple(b - a for a, b in zip(initial_value, final_value, strict=True))
    gross_buy = sum((max(ZERO, d) for d in changes), ZERO)
    forced = e * V
    voluntary = sum((max(ZERO, -d) for d in changes), ZERO)
    gross_sale = forced + voluntary
    opening = V - forced - sum(initial_value, ZERO)
    paid = (1 + BUY) * gross_buy
    free = opening - paid
    forced_pending = (1 - SELL) * forced
    pending = forced_pending + (1 - SELL) * voluntary
    stock = sum(final_value, ZERO)
    nav = free + pending + stock
    balance = dict(opening=opening, paid=paid, free=free, pending=pending,
                   stock=stock, nav=nav, funded=free >= 0)
    capped = stock <= Fraction(4, 5) * nav and max(final_value, default=ZERO) <= nav / 10
    release = V * sum(c, ZERO) - sum(initial_value, ZERO)
    return Settlement(balance, forced_pending, release, gross_buy, gross_sale,
                      initial != final, capped)


def cash(u, variant):
    """Точные суммы в USD, None при отсутствии необходимой цены"""
    result = _settlement(u, variant)
    return None if result is None else result.balance
