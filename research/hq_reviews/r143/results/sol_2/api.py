"""Логарифмические вклады двух направлений торговли"""

from math import fsum, isfinite, log1p

from r143 import feed


CONTROLS = ("equal", "base")
METRICS = ("buys", "sells", "total", "shortfall")


class Invalid(ValueError):
    """Причина остановки без данных счета"""


def monthly(row, control):
    if control not in CONTROLS:
        raise Invalid("CONTROL")
    hist = row["goals"]["hist"]
    other = row["goals"][control]
    r = row["r"]
    if len(hist) != len(other) or len(hist) != len(r):
        raise Invalid("OUTCOME_WIDTH")
    if any((a > 0 or b > 0) and (v is None or not isfinite(v))
           for a, b, v in zip(hist, other, r, strict=True)):
        raise Invalid("OUTCOME_UNKNOWN")

    buy = set(row["groups"]["buy"]["ids"])
    sell = set(row["groups"]["sell"]["ids"])
    if buy & sell or not (buy | sell) <= set(range(len(r))):
        raise Invalid("SIDE_GROUPS")
    delta = tuple(a - b for a, b in zip(hist, other, strict=True))
    if any(d and i not in buy and i not in sell for i, d in enumerate(delta)):
        raise Invalid("MOVE_OUTSIDE_GROUP")
    buy_price = fsum(delta[i] * r[i] for i in sorted(buy) if delta[i])
    sell_price = fsum(delta[i] * r[i] for i in sorted(sell) if delta[i])
    gh, gc = row["g"]["hist"], row["g"][control]
    if not all(isfinite(g) and g > 0 for g in (gh, gc)):
        raise Invalid("MULTIPLIER")
    change = gh - gc
    ratio = change / gc
    direct = log1p(ratio)
    slope = (direct / ratio) / gc if ratio else 1 / gc
    buys, sells = slope * buy_price, slope * sell_price
    total = fsum((buys, sells))
    if abs(fsum((buy_price, sell_price, -change))) > feed.EPS or abs(total - direct) > feed.EPS:
        raise Invalid("ATTRIBUTION_IDENTITY")
    return dict(buys=buys, sells=sells, total=total,
                shortfall=max(0.0, 1 - gh) - max(0.0, 1 - gc))


def attribution(rows, control):
    if not rows:
        raise Invalid("EMPTY_PANEL")
    effects = [monthly(row, control) for row in rows]
    buys, sells, shortfall = (fsum(r[k] for r in effects) / len(effects) for k in ("buys", "sells", "shortfall"))
    return dict(buys=buys, sells=sells, total=fsum((buys, sells)), shortfall=shortfall)
