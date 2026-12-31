"""Допуск уже рассчитанных покупок по остатку связанных продаж"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r139 import feed as previous
from r139.results.sol_3.api import ledger

V, STRICT_END = previous.V, previous.STRICT_END
ALL, ONE, SELL = previous.ALL, previous.ONE, previous.SELL
check, total = previous.check, previous.total
MODES = ("strict", "risk")


def prepare(s):
    """На входе результат R139 до теста lock"""
    delta = previous.decide(s, "lock")
    if delta is None:
        return dict(state=s, kind="STOP")
    sell = tuple(i for i, d in enumerate(delta) if d < 0)
    buy = tuple(i for i, d in enumerate(delta) if d > 0)
    kind = ("MIXED" if sell else "BUY") if buy else ("SELL" if sell else "EMPTY")
    b = ledger(s)
    A = b["nav"]
    F = s["X"] + total(s["prices"][i] * s["target"][i] / V for i in s["known"])
    unit = tuple(s["prices"][i] / V for i in sell)
    amounts = tuple(-delta[i] for i in sell)
    v = tuple(price * s["target"][i] for price, i in zip(unit, sell, strict=True))
    individual = tuple((ONE * A - x) / (1 - ONE * SELL) for x in v)
    goals = tuple(s["w"][i] - x for i, x in zip(sell, v, strict=True))
    basket = (ALL * A - F) / (1 - ALL * SELL)
    check(min(b["free_low"], basket, *individual, *goals) >= 0, "Исходный допуск")
    return dict(
        state=s,
        kind=kind,
        sell=sell,
        buy=buy,
        unit=unit,
        amounts=amounts,
        v=v,
        A=A,
        F=F,
        individual=individual,
        goals=goals,
        basket=basket,
    )


def bounds(t, mode):
    """Максимальные остатки по одной строке до проверки совокупного лимита"""
    check(mode in MODES and t["kind"] == "MIXED", "Область допуска")
    return tuple(
        min(n, (min(r, g) if mode == "strict" else r) // p)
        for n, r, g, p in zip(
            t["amounts"], t["individual"], t["goals"], t["unit"], strict=True
        )
    )


def valid(t, remaining):
    check(
        t["kind"] == "MIXED"
        and isinstance(remaining, (tuple, list))
        and len(remaining) == len(t["amounts"])
        and all(
            type(x) is int and 0 <= x <= n
            for x, n in zip(remaining, t["amounts"], strict=True)
        ),
        "Остатки продаж",
    )


def value(t, remaining):
    valid(t, remaining)
    return total(x * p for x, p in zip(remaining, t["unit"], strict=True))


def permit(t, remaining, mode="strict"):
    valid(t, remaining)
    caps = bounds(t, mode)
    return (
        all(x <= n for x, n in zip(remaining, caps, strict=True))
        and value(t, remaining) <= t["basket"]
    )


def greedy(t, mode):
    cap = bounds(t, mode)
    out = [0] * len(cap)
    free = t["basket"]
    for i in sorted(range(len(cap)), key=lambda i: (t["unit"][i], i)):
        out[i] = min(cap[i], free // t["unit"][i])
        free -= out[i] * t["unit"][i]
    return tuple(out)


def walk(root):
    for s in previous.walk(root):
        yield prepare(s)
