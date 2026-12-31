"""Денежный счет кандидата до допуска"""

from fractions import Fraction


V = 100_000
ZERO = Fraction(0)
BUY = Fraction(2001, 1_000_000)
SELL = Fraction(1999, 1_000_000)


def ledger(s):
    """Точные суммы в долях входящего счета"""
    changes = tuple(Fraction(s["prices"][i]) * s["delta"][i] / V for i in s["known"])
    buys = sum((max(ZERO, v) for v in changes), ZERO)
    sales = Fraction(s["e"]) + sum((max(ZERO, -v) for v in changes), ZERO)
    opening_low = Fraction(s["C"])
    paid = (1 + BUY) * buys
    free_low = opening_low - paid
    return dict(
        opening_low=opening_low,
        paid=paid,
        free_low=free_low,
        free_high=free_low + Fraction(s["X"]),
        pending=(1 - SELL) * sales,
        nav=1 - BUY * buys - SELL * sales,
    )
