"""Разовые исходы трех заранее рассчитанных пакетов"""

from dataclasses import dataclass
from math import expm1, fsum, isfinite, log1p

from r138 import feed
from r138.results.sol_2.api import Invalid, outcome


TARGETS = ("robust", "history", "half", "full", "floor")
CONTROLS = TARGETS[1:]
METHOD_PAIRS = (("simple", "retain"), ("simple", "radial"), ("retain", "radial"))
METRICS = ("growth", "investment", "turnover", "commission_saved", "shift_saved", "price", "multiplier")
COUNTS = {"STRICT": 270, "LATE": 30}


@dataclass(frozen=True)
class Month:
    end: str
    ready: bool
    comparisons: dict
    controls: dict
    losses: dict


def require(condition, reason):
    if not condition:
        raise Invalid(reason)


def cap(capital, c, target, cash):
    limits = tuple(min(v, 0.1 * capital) for v in target)
    keep = fsum(min(v, u) for v, u in zip(c, limits, strict=True))
    return min(fsum(limits), 0.8 * capital, keep + cash / (1 + feed.BUY))


def validate(s):
    """Доступность денег и верхняя граница упущенного вложения до котировок"""
    c, e = s["c"], s["e"]
    Q = fsum((*c, e))
    require(len(c) <= 16 and all(0 <= v <= 1 for v in (*c, e)) and 0 <= Q <= 1, "OPENING_ACCOUNT")
    cash = 1 - Q
    for name in TARGETS:
        target = s["targets"][name]
        plans = s["plans"][name]
        require(len(target) == len(c) and all(0 <= w <= 1 for w in target), "TARGET")
        for method in feed.METHODS:
            p = plans[method]
            v, B, S, F, A, turn, balance = (p[k] for k in ("v", "B", "S", "F", "A", "turn", "cash"))
            require(len(v) == len(target) and all(isfinite(x) for x in (*v, B, S, F, A, turn, balance)),
                    "PACKAGE_SHAPE")
            require(B >= 0 and S >= 0 and 0 < A <= 1 and F <= 0.8 * A + feed.TOL, "PACKAGE_LIMIT")
            require(all(0 <= x <= min(w, 0.1 * A) + feed.TOL for x, w in zip(v, target, strict=True)),
                    "ISSUE_LIMIT")
            require((1 + feed.BUY) * B <= cash + feed.TOL, "DELAYED_CASH")
            deltas = [x - y for x, y in zip(v, c, strict=True)]
            checks = (
                B - fsum(max(0.0, x) for x in deltas),
                S - fsum((e, *(max(0.0, -x) for x in deltas))),
                F - fsum(v),
                A - fsum((1, -feed.BUY * B, -feed.SELL * S)),
                turn - fsum((B, S)),
                balance - (A - F),
                balance - fsum((cash, (1 - feed.SELL) * S, -(1 + feed.BUY) * B)),
            )
            require(all(abs(x) <= feed.TOL for x in checks), "CASH_IDENTITY")
        simple, retain = plans["simple"], plans["retain"]
        A0 = simple["A0"]
        require(0 <= A0 <= 1 and retain["A"] + feed.TOL >= A0, "RESERVE")
        cap0 = cap(A0, c, target, cash)
        upper = cap(retain["A"], c, target, cash) - cap0
        missed = retain["F"] - simple["F"]
        require(abs(simple["F"] - cap0) <= feed.TOL and -feed.TOL <= missed <= upper + feed.TOL,
                "EXPOSURE_BOUND")


def pair(left, right, marked_left, marked_right, actual):
    investment = fsum((left["F"], -right["F"]))
    turn = fsum((left["turn"], -right["turn"]))
    fee = feed.FEE * fsum(((1 + feed.SHIFT) * (right["B"] - left["B"]),
                           (1 - feed.SHIFT) * (right["S"] - left["S"])))
    shift = -feed.SHIFT * turn
    require(abs(fsum((left["A"], -right["A"], -fee, -shift))) <= feed.TOL, "COST_IDENTITY")
    price = multiplier = growth = None
    if marked_left["growth"] is not None and marked_right["growth"] is not None:
        price = fsum((a - b) * r for a, b, r in zip(left["v"], right["v"], actual, strict=True) if a != b)
        multiplier = fsum((fee, shift, price))
        growth = log1p(multiplier / marked_right["multiplier"])
        require(abs(fsum((marked_left["multiplier"], -marked_right["multiplier"], -multiplier))) <= feed.TOL
                and abs(fsum((marked_left["growth"], -marked_right["growth"], -growth))) <= feed.TOL, "PAIR_IDENTITY")
    return dict(growth=growth, investment=investment, turnover=turn, commission_saved=fee, shift_saved=shift,
                price=price, multiplier=multiplier)


def measure(s, actual):
    evaluated = {}
    for name in TARGETS:
        for method in feed.METHODS:
            p = s["plans"][name][method]
            value = outcome(s, actual, name, method)
            if value["multiplier"] is not None:
                holdings = fsum(v * (1 + r) for v, r in zip(p["v"], actual, strict=True) if v > 0)
                require(abs(fsum((p["cash"], holdings, -value["multiplier"]))) <= feed.TOL, "MONTHLY_ACCOUNT")
            evaluated[name, method] = value

    def compared(left, right):
        ln, lm = left
        rn, rm = right
        return pair(s["plans"][ln][lm], s["plans"][rn][rm], evaluated[left], evaluated[right], actual)

    comparisons = {(name, a, b): compared((name, a), (name, b))
                   for name in TARGETS for a, b in METHOD_PAIRS}
    controls = {name: compared(("robust", "simple"), (name, "simple")) for name in CONTROLS}
    middle = [comparisons["robust", a, b]["growth"] for a, b in METHOD_PAIRS]
    if None not in middle:
        require(abs(fsum((middle[0], middle[2], -middle[1]))) <= feed.TOL, "GROWTH_IDENTITY")
    growths = {method: evaluated["robust", method]["growth"] for method in feed.METHODS}
    losses = {method: None if value is None else -expm1(value) for method, value in growths.items()}
    return Month(s["end"], s["ready"], comparisons, controls, losses)


def read(root):
    rows = []
    try:
        for s, _, actual in feed.walk(root, validate):
            require(not rows or rows[-1].end < s["end"], "CALENDAR_ORDER")
            rows.append(measure(s, actual))
    except Invalid as error:
        return rows, error.args[0]
    except (ValueError, KeyError, TypeError, ArithmeticError, RuntimeError, OSError) as error:
        return rows, "FEED_" + type(error).__name__.upper()
    strict = sum(r.end <= feed.STRICT_END for r in rows)
    n = (strict, len(rows) - strict)
    return rows, None if n == tuple(COUNTS.values()) else "CALENDAR_COUNT"
