"""Публикуемый вымышленный пример для экрана приказов"""

from math import fsum

from r137.results.sol_4.api import FEE, SHIFT, limits, orders

CAPITAL = 100_000


def example_input():
    v = (0.05, 0.02, 0.0, 0.0, *(0.09,) * 7)
    plan = {"v": v}
    return {
        "c": (0.0, 0.1, 0.1, 0.1, *(0.09,) * 7),
        "e": 0.019875,
        "plans": {("robust", mode): {"retain": plan} for mode in ("available", "delayed")},
    }


def example():
    s = example_input()
    order = orders(s, "robust", "delayed", "retain")
    names = ("Новая A", "Связанная B", "Связанная C", "Связанная D")
    v = s["plans"]["robust", "delayed"]["retain"]["v"]
    rows = []
    for i, name in enumerate(names):
        rows.append((name, s["c"][i], v[i], order["buys"][i], order["linked_sales"][i], 0))
    rows.extend((
        ("Семь удержанных выпусков", fsum(s["c"][4:]), fsum(v[4:]), 0, 0, 0),
        ("Выход без связи", s["e"], 0, 0, 0, s["e"]),
    ))
    fields = ("before_usd", "target_usd", "buy_usd", "linked_sale_usd", "forced_sale_usd")
    table = [{"line": name, **{k: round(x * CAPITAL, 2) for k, x in zip(fields, values, strict=True)}}
             for name, *values in rows]
    cash = fsum((1, -s["e"], *(-x for x in s["c"])))
    paid = order["buy_total"] * (1 + SHIFT) * (1 + FEE)
    proceeds = order["sale_total"] * (1 - SHIFT) * (1 - FEE)
    return {
        "source": "SYNTHETIC_ONLY", "capital_usd": CAPITAL, "orders": table,
        "buy_mark_usd": round(order["buy_total"] * CAPITAL, 2),
        "sale_mark_usd": round(order["sale_total"] * CAPITAL, 2),
        "cash_before_usd": round(cash * CAPITAL, 2),
        "buy_paid_usd": round(paid * CAPITAL, 3),
        "sale_net_usd": round(proceeds * CAPITAL, 5),
        "free_before_proceeds_usd": round((cash - paid) * CAPITAL, 3),
        "limits": {mode: limits(s, "robust", mode, "retain") for mode in ("delayed", "available")},
    }
