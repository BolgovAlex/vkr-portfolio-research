"""Оценка готовых разовых проб на сохраненном входе B"""

from math import fsum, isfinite, log1p

from r143 import feed
from r143.results.sol_2.api import CONTROLS, Invalid, monthly


ARMS = ("hist", "equal", "base")
PUBLIC_LOGS = (("hist", "equal"), ("hist", "base"), ("equal", "base"),
               ("dust_hist", "dust_equal"), ("dust_hist", "hist"), ("dust_hist", "base"),
               ("dust_equal", "base"), ("full", "base"))


def require(condition, reason):
    if not condition:
        raise Invalid(reason)


def validate(row):
    c, e, fee, actual = (row[k] for k in ("c", "e", "fee", "r"))
    base = row["goals"]["base"]
    require(len(c) == len(base) == len(actual) == len(row["h"]), "OUTCOME_WIDTH")
    require(all(isfinite(v) and v >= 0 for v in (*c, e, fee)) and fsum((*c, e)) <= 1 + feed.EPS, "OPENING")
    require(all(r is not None and isfinite(r) for r in actual), "OUTCOME_UNKNOWN")
    require(row["ready"] or not actual, "INACTIVE_BASKET")
    initial = feed.sides(c, e, base)
    require(abs(feed.FEE * fsum(initial) - fee) <= feed.EPS, "BASE_FEE")
    for arm in feed.ARMS:
        target = row["goals"][arm]
        marked = row["g"][arm]
        require(len(target) == len(c) and isfinite(marked) and marked > 0, "MULTIPLIER")
        require(all(0 <= q <= 0.1 * (1 - fee) + feed.EPS for q in target)
                and fsum(target) <= 0.8 * (1 - fee) + feed.EPS, "LIMITS")
        require(abs(fsum(target) - fsum(base)) <= feed.EPS, "EQUITY_MASS")
        require(all(abs(a - b) <= feed.EPS for a, b in zip(feed.sides(c, e, target), initial, strict=True)),
                "SIDE_TOTALS")
        post_trade_cash = fsum((1, -fee, -fsum(target)))
        close_stock = fsum(q * (1 + r) for q, r in zip(target, actual, strict=True))
        require(abs(fsum((post_trade_cash, close_stock, -marked))) <= feed.EPS, "CASH_IDENTITY")
    for side, sign in (("buy", 1), ("sell", -1)):
        expected = tuple(i for i, (x, h, v) in enumerate(zip(base, row["h"], c, strict=True))
                         if x > 0 and h > 0 and sign * (x - v) > 0)
        require(tuple(row["groups"][side]["ids"]) == expected, "SIDE_GROUPS")


def measure(row):
    validate(row)
    moved = fsum(row["groups"][side]["moved"] for side in ("buy", "sell"))
    require(isfinite(moved) and moved >= 0, "MOVE_AMOUNT")
    g = row["g"]
    return dict(
        ready=row["ready"], moved=moved,
        effects={name: monthly(row, name) for name in CONTROLS},
        negative_part={name: max(0.0, 1 - g[name]) for name in ARMS},
        public_logs={(a, b): log1p((g[a] - g[b]) / g[b]) for a, b in PUBLIC_LOGS},
    )


def read(root):
    measurements = []
    try:
        for i, row in enumerate(feed.walk(root)):
            require(i < feed.N and (row["day"], row["end"]) == (feed.DAYS[i], feed.DAYS[i + 1]), "CALENDAR")
            measurements.append(measure(row))
    except Invalid as error:
        return measurements, error.args[0]
    except (ValueError, KeyError, TypeError, ArithmeticError, RuntimeError, OSError) as error:
        return measurements, "INPUT_" + type(error).__name__.upper()
    return measurements, None if len(measurements) == feed.N else "CALENDAR_COUNT"
