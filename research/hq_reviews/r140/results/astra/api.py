"""Худшие запасы, полученные прямой оценкой конечных состояний"""

from r140 import feed

BUY = feed.previous.BUY


def _corner(t, left):
    """Все покупки исполнены, left акций не проданы, x = c"""
    s = t["state"]
    fills = list(s["delta"])
    for i, qty in zip(t["sell"], left, strict=True):
        fills[i] += qty

    cash = 1 - s["e"]
    sales = s["e"]
    equity = list(s["c"])
    for i, price in enumerate(s["prices"]):
        if price is None:
            cash -= equity[i]
            continue
        unit = price / feed.V
        cash -= unit * s["before"][i]
        equity[i] = unit * (s["before"][i] + fills[i])
        if fills[i] > 0:
            cash -= (1 + BUY) * unit * fills[i]
        else:
            sales -= unit * fills[i]

    stock = sum(equity)
    nav = cash + (1 - feed.SELL) * sales + stock
    return dict(cash=cash, total=feed.ALL * nav - stock,
                single=feed.ONE * nav - max(equity),
                goal=min(s["w"][i] - equity[i] for i in t["sell"]))


def _passed(margins, mode):
    return min(margins["cash"], margins["total"], margins["single"]) >= 0 and (
        mode == "risk" or margins["goal"] >= 0
    )


def extreme(t, remaining, mode):
    """Минимумы по всем допустимым исполнениям для одного остатка продаж"""
    feed.valid(t, remaining)
    feed.check(mode in feed.MODES, "Режим допуска")
    zero = (0,) * len(remaining)
    corners = {zero, tuple(remaining)}
    for j, qty in enumerate(remaining):
        if qty:
            corners.add(zero[:j] + (qty,) + zero[j + 1:])
    states = [_corner(t, left) for left in corners]
    margins = {key: min(x[key] for x in states) for key in states[0]}
    return dict(**margins, passed=_passed(margins, mode))
