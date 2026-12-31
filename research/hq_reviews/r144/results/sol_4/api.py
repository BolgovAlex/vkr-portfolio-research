"""Пересчет капитала фиксированной структуры при общем смещении цены"""

from itertools import groupby
from math import fsum, isfinite

from r144.feed import ARMS, EPS, FEE, gain

GRID = (0, 1, 5, 10, 25, 50, 100)


def _capital(c, e, q, buy_rate, sell_rate):
    """Решение на линейном участке между сменами стороны"""
    breaks = sorted((old / weight, weight) for old, weight in zip(c, q, strict=True) if old < weight)
    left = 0.0
    value = sell_rate * fsum((e, *c))
    slope = 1 - sell_rate * fsum(q)
    if value >= 1 or slope <= 0:
        raise ValueError("CAPITAL_DOMAIN")
    for right, group in groupby(breaks, key=lambda p: p[0]):
        at_right = fsum((value, (right - left) * slope))
        if at_right >= 1:
            return left + (1 - value) / slope
        slope += (buy_rate + sell_rate) * fsum(weight for _, weight in group)
        left, value = right, at_right
    return left + (1 - value) / slope


def _weights(point):
    if "q" in point:
        return point["q"]
    capital = point["A"]
    if not 0 < capital <= 1:
        raise ValueError("REPRICE_STRUCTURE")
    return tuple(value / capital for value in point["x"])


def _costs(row, arm, bp):
    if arm not in ARMS or type(bp) is not int or bp not in GRID:
        raise ValueError("REPRICE_INPUT")
    q, c, e = _weights(row["points"][arm]), row["c"], row["e"]
    if (
        len(c) != len(q) or not all(isfinite(x) and x >= 0 for x in (*q, *c, e))
        or fsum((e, *c)) > 1 + EPS
    ):
        raise ValueError("REPRICE_STRUCTURE")
    slip = bp / 10_000
    buy_rate = FEE * (1 + slip) + slip
    sell_rate = FEE * (1 - slip) + slip
    capital = _capital(c, e, q, buy_rate, sell_rate)
    if not 0 < capital <= 1 + EPS:
        raise ValueError("REPRICE_BALANCE")
    capital = min(capital, 1.0)
    x = tuple(capital * weight for weight in q)
    if max(x, default=0.0) > 0.1 * capital + EPS or fsum(x) > 0.8 * capital + EPS:
        raise ValueError("REPRICE_STRUCTURE")
    moves = tuple(target - old for target, old in zip(x, c, strict=True))
    buys = fsum(d for d in moves if d > 0)
    sells = fsum((e, *(-d for d in moves if d < 0)))
    commission = FEE * fsum(((1 + slip) * buys, (1 - slip) * sells))
    slippage = slip * fsum((buys, sells))
    if abs(fsum((capital, commission, slippage, -1))) > EPS:
        raise ValueError("REPRICE_BALANCE")
    return {"A": capital, "buys": buys, "sells": sells, "commission": commission, "slippage": slippage}


def _outcome(row, arm, capital):
    q = _weights(row["points"][arm])
    return gain({"A": capital, "x": tuple(capital * weight for weight in q)}, row["r"])


def reprice(row, arm, bp):
    """Вернуть пересчитанные затраты и множитель после наблюдения исхода"""
    point = _costs(row, arm, bp)
    return point | {"factor": _outcome(row, arm, point["A"])}
