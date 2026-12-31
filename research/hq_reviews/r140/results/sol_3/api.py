"""Денежные границы для фиксированного смешанного пакета"""

from fractions import Fraction


V = 100_000
ZERO = Fraction(0)
BUY = Fraction(2001, 1_000_000)
SELL = Fraction(1999, 1_000_000)
MODES = ("strict", "risk")


def _residual(t, mode):
    if t["kind"] != "MIXED" or mode not in MODES:
        raise ValueError("MIXED_MODE")
    budget = Fraction(t["basket"])
    units = tuple(map(Fraction, t["unit"]))
    if budget < 0 or any(price <= 0 for price in units):
        raise ValueError("RESIDUAL_LIMIT")
    caps = tuple(min(n, (min(individual, goal) if mode == "strict" else individual) // price)
                 for n, individual, goal, price in
                 zip(t["amounts"], t["individual"], t["goals"], units, strict=True))
    if min(caps, default=-1) < 0:
        raise ValueError("RESIDUAL_LIMIT")

    # Самые дешевые разрешенные акции дают максимум по количеству
    room = budget
    remaining = [0] * len(units)
    for i in sorted(range(len(units)), key=lambda j: (units[j], j)):
        remaining[i] = min(caps[i], room // units[i])
        room -= remaining[i] * units[i]
    lower = sum((x * price for x, price in zip(remaining, units, strict=True)), ZERO)
    upper = min(budget, sum((n * price for n, price in zip(caps, units, strict=True)), ZERO))
    return lower, upper


def funding(t, mode):
    """Точные суммы в долях входящего счета, требования при жадном остатке"""
    lower, upper = _residual(t, mode)
    s = t["state"]
    open_value = sum((n * Fraction(price) for n, price in zip(t["amounts"], t["unit"], strict=True)), ZERO)
    buy_value = sum((Fraction(s["prices"][i]) * s["delta"][i] / V for i in t["buy"]), ZERO)
    gross_full_sale = Fraction(s["e"]) + open_value
    return dict(
        open_value=open_value,
        lower=lower,
        upper=upper,
        cash=Fraction(s["C"]) - (1 + BUY) * buy_value,
        pending_min=(1 - SELL) * (gross_full_sale - lower),
        pending_max=(1 - SELL) * gross_full_sale,
    )
