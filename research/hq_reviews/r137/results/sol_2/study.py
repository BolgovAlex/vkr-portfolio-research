"""Оценка готовых пакетов на общей разовой денежной базе"""

from dataclasses import dataclass
from math import fsum, isfinite, log1p, ulp

from r137 import feed
from r137.results.sol_2.api import Invalid, outcome


TARGETS = ("robust", "history", "half", "full", "floor")
CONTROLS = ("history", "half", "full")
MAIN = ("robust", "delayed")
COUNTS = {"STRICT": 270, "LATE": 30}
METRICS = ("investment", "growth", "turnover")
LEGS = (("retain", "radial"), ("matched", "radial"), ("retain", "matched"))
COMPONENTS = ("cost_saving", "price", "multiplier")


@dataclass(frozen=True)
class Month:
    end: str
    ready: bool
    pairs: dict
    models: dict
    legs: dict
    growth: dict


def require(condition, reason):
    if not condition:
        raise Invalid(reason)


def maximum_gap(c, total, cash, target, delayed, plan):
    """Верхняя граница положительного отклонения от выданного F"""
    A, F = plan["A"], plan["F"]
    limits = tuple(min(w, 0.1 * A) for w in target)
    H = fsum(min(v, limit) for v, limit in zip(c, limits, strict=True))
    cap = min(fsum(limits), 0.8 * A)
    if delayed:
        cap = min(cap, H + cash / (1 + feed.BUY))
    retained = min(F, H)
    A_max = fsum((1, -feed.BUY * (F - retained), -feed.SELL * (total - retained)))
    rounding = 32 * ulp(1.0)
    stock_gap = max(0.0, cap - F) + rounding
    capital_gap = max(0.0, A_max - A) + rounding
    h_lip = 0.1 * len(c)
    f_lip = max(0.8, h_lip)
    slope = feed.SELL * f_lip + (feed.BUY + feed.SELL) * h_lip
    require(slope < 1, "MAXIMUM_DOMAIN")
    return stock_gap + f_lip * (capital_gap + feed.SELL * stock_gap) / (1 - slope)


def validate(s):
    """Проверить бюджет, лимиты и остаток сертификата до чтения исхода"""
    c, e = s["c"], s["e"]
    total = fsum((*c, e))
    require(len(c) <= 16 and all(isfinite(x) and x >= 0 for x in (*c, e)) and total <= 1 + feed.TOL,
            "OPENING_ACCOUNT")
    cash = max(0, 1 - total)
    for (name, mode), plans in s["plans"].items():
        target = s["targets"][name]
        for plan in plans.values():
            v, B, S, F, A, turn, balance = (plan[k] for k in ("v", "B", "S", "F", "A", "turn", "cash"))
            require(len(v) == len(c) == len(target) and all(isfinite(x) for x in (*v, *target, B, S, F, A, turn, balance)),
                    "PACKAGE_SHAPE")
            require(B >= 0 and S >= 0 and 0 < A <= 1 + feed.TOL and F <= 0.8 * A + feed.TOL, "PACKAGE_LIMIT")
            require(all(0 <= x <= min(w, 0.1 * A) + feed.TOL for x, w in zip(v, target, strict=True)),
                    "ISSUE_LIMIT")
            require(mode != "delayed" or (1 + feed.BUY) * B <= cash + feed.TOL, "DELAYED_CASH")
            flows = [x - y for x, y in zip(v, c, strict=True)]
            errors = (
                B - fsum(max(0.0, x) for x in flows),
                S - fsum((e, *(max(0.0, -x) for x in flows))),
                F - fsum(v),
                A - fsum((1, -feed.BUY * B, -feed.SELL * S)),
                turn - fsum((B, S)),
                balance - (A - F),
                balance - fsum((cash, (1 - feed.SELL) * S, -(1 + feed.BUY) * B)),
            )
            require(all(abs(err) <= feed.TOL for err in errors), "CASH_IDENTITY")
        ray, match, retain = (plans[k] for k in ("radial", "matched", "retain"))
        require(abs(ray["F"] - match["F"]) <= feed.TOL, "MATCHED_F")
        require(maximum_gap(c, total, cash, target, mode == "delayed", retain) <= feed.TOL, "MAXIMUM_GAP")


def contrast(left, right, left_out, right_out, actual):
    invest = fsum((left["F"], -right["F"]))
    turn = fsum((left["turn"], -right["turn"]))
    cost = fsum((feed.BUY * (right["B"] - left["B"]), feed.SELL * (right["S"] - left["S"])))
    require(abs(fsum((left["A"], -right["A"], -cost))) <= feed.TOL, "COST_IDENTITY")
    price = multiplier = growth = None
    if left_out["growth"] is not None and right_out["growth"] is not None:
        price = fsum((a - b) * r for a, b, r in zip(left["v"], right["v"], actual, strict=True) if a != b)
        multiplier = fsum((cost, price))
        growth = log1p(multiplier / right_out["multiplier"])
        require(abs(fsum((left_out["multiplier"], -right_out["multiplier"], -multiplier))) <= feed.TOL
                and abs(fsum((left_out["growth"], -right_out["growth"], -growth))) <= feed.TOL, "OUTCOME_IDENTITY")
    return dict(investment=invest, growth=growth, turnover=turn, cost_saving=cost, price=price, multiplier=multiplier)


def measure(s, actual):
    scored = {}
    for (name, mode), plans in s["plans"].items():
        for method, plan in plans.items():
            value = outcome(s, actual, name, mode, method)
            if value["multiplier"] is not None:
                holdings = fsum(v * (1 + r) for v, r in zip(plan["v"], actual, strict=True) if v > 0)
                require(abs(fsum((plan["cash"], holdings, -value["multiplier"]))) <= feed.TOL, "MONTHLY_ACCOUNT")
            scored[name, mode, method] = value

    def compared(left, right):
        ln, lm, lx = left
        rn, rm, rx = right
        return contrast(s["plans"][ln, lm][lx], s["plans"][rn, rm][rx], scored[left], scored[right], actual)

    pairs = {(name, mode): compared((name, mode, "retain"), (name, mode, "radial"))
             for name in TARGETS for mode in feed.MODES}
    models = {(name, mode): compared(("robust", mode, "retain"), (name, mode, "retain"))
              for name in CONTROLS for mode in feed.MODES}
    legs = {LEGS[0]: pairs[MAIN]}
    legs.update({(a, b): compared((*MAIN, a), (*MAIN, b)) for a, b in LEGS[1:]})
    for metric in COMPONENTS:
        a, b, whole = (legs[key][metric] for key in (*LEGS[1:], LEGS[0]))
        if a is not None and b is not None:
            require(whole is not None and abs(fsum((a, b, -whole))) <= feed.TOL, "DECOMPOSITION")
    growth = {method: scored[*MAIN, method]["growth"] for method in feed.METHODS}
    return Month(s["end"], s["ready"], pairs, models, legs, growth)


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
    counts = (strict, len(rows) - strict)
    return rows, None if counts == tuple(COUNTS.values()) else "CALENDAR_COUNT"
