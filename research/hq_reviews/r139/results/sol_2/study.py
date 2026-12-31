"""Счетчики допуска и точная сверка на наблюдаемом подмножестве"""

from dataclasses import dataclass
from fractions import Fraction

from r138.results.sol_3.api import cash as r138_cash
from r138.results.sol_4.api import orders as r138_orders
from r139 import feed
from r139.results.sol_2.api import access


ZERO = Fraction(0)
WINDOW_COUNTS = {"STRICT": 107, "LATE": 30}
GROUPS = ("complete", "new", "old")
RULES = ("funds", "equity", "individual", "covered", "frozen")
MONEY = ("opening", "paid", "free", "pending", "stock", "nav")
REFERENCE_FIELDS = ("before", "target", "delta", *MONEY, "funded", "capped", "admitted")


class Invalid(ValueError):
    """Код причины, пригодный для публикации"""


@dataclass(frozen=True)
class DateCounts:
    end: str
    ready: bool
    group: str
    gates: dict
    coverage: dict
    failures: tuple
    relaxed_active: bool
    reference: dict


def require(condition, reason):
    if not condition:
        raise Invalid(reason)


def audit(s):
    """Проверить количества и бюджет на худшей границе неизвестной стоимости"""
    c, w, prices = s["c"], s["w"], s["prices"]
    known, held, skipped = [], [], []
    starting, ending, buys, sales = [], [], [], []
    for i, (old, goal, p, before, target, delta) in enumerate(
        zip(c, w, prices, s["before"], s["target"], s["delta"], strict=True)
    ):
        require(type(delta) is int, "ORDER_TYPE")
        if p is None:
            expected = None if old > 0 else 0
            require(before == target == expected and delta == 0, "UNPRICED_ORDER")
            if old > 0:
                held.append(i)
            elif goal > 0:
                skipped.append(i)
            continue
        require(p > 0 and type(before) is int and type(target) is int and target >= 0, "QUANTITY")
        require(before == old * feed.V // p and delta == target - before, "QUANTITY_IDENTITY")
        known.append(i)
        starting.append(p * before)
        ending.append(p * target)
        buys.append(p * max(0, delta))
        sales.append(p * max(0, -delta))
    require((tuple(known), tuple(held), tuple(skipped)) == (s["known"], s["held"], s["skipped"]), "COVERAGE_KEYS")
    group = "old" if held else "new" if skipped else "complete"
    require(group == s["group"], "COVERAGE_GROUP")
    frozen_max = sum((c[i] for i in held), ZERO) * feed.V
    largest_frozen = max((c[i] for i in held), default=ZERO) * feed.V
    forced = s["e"] * feed.V
    gross_buys = sum(buys, ZERO)
    gross_sales = forced + sum(sales, ZERO)
    opening = feed.V - forced - sum(starting, ZERO) - frozen_max
    paid = (1 + feed.BUY) * gross_buys
    free = opening - paid
    pending = (1 - feed.SELL) * gross_sales
    stock = sum(ending, ZERO)
    nav = feed.V - feed.BUY * gross_buys - feed.SELL * gross_sales
    require(opening == s["C"] * feed.V and nav == free + pending + stock + frozen_max, "CASH_IDENTITY")
    require(nav > 0, "NAV_DOMAIN")
    limit = dict(
        funds=free >= 0,
        equity=stock + frozen_max <= feed.ALL * nav,
        individual=max((*ending, largest_frozen)) <= feed.ONE * nav,
        covered=all(value <= w[i] * feed.V for i, value in zip(known, ending, strict=True)),
        frozen=all(c[i] <= w[i] for i in held),
    )
    require(limit == feed.checks(s), "LIMIT_CHECK_MISMATCH")
    balance = dict(opening=opening, paid=paid, free=free, pending=pending, stock=stock, nav=nav)
    return limit, balance


def compare_r138(s, balance, limit, admission):
    """Сверить точные величины внутри процесса, вернуть только флаги"""
    u = {k: s[k] for k in ("c", "w", "e", "prices")}
    u["v"] = feed.previous.simple(u["c"], u["e"], u["w"], exact=True)["v"]
    tickets = r138_orders(u, "safe")
    cash = r138_cash(u, "safe")
    if tickets is None or cash is None:
        return dict.fromkeys(REFERENCE_FIELDS)
    checks = {k: s[k] == tickets[k] for k in ("before", "target", "delta")}
    checks.update({k: balance[k] - cash[k] == 0 for k in MONEY})
    checks["funded"] = limit["funds"] == tickets["funded"] == cash["funded"]
    checks["capped"] = tickets["capped"] == (limit["equity"] and limit["individual"])
    checks["admitted"] = admission == (tickets["funded"] and tickets["capped"])
    return checks


def observe(s):
    limit, balance = audit(s)
    gates = {mode: access(s, mode) for mode in feed.MODES}
    for mode, gate in gates.items():
        require(gate["admitted"] == (gate["eligible"] and all(limit.values())), "ADMISSION")
        require(gate["active"] == (gate["admitted"] and any(s["delta"])), "ACTIVITY")
    require(not gates["complete"]["eligible"] or gates["skip"]["eligible"], "NESTING")
    require(gates["lock"]["eligible"], "NESTING")
    if s["group"] != "old":
        require(gates["skip"] == gates["lock"], "SKIP_LOCK_MISMATCH")
    c, w, prices = s["c"], s["w"], s["prices"]
    coverage = dict(
        needed=sum(bool(old or goal) for old, goal in zip(c, w, strict=True)),
        known=sum(p is not None and bool(old or goal) for old, goal, p in zip(c, w, prices, strict=True)),
        old=sum(old > 0 for old in c),
        old_known=sum(old > 0 and p is not None for old, p in zip(c, prices, strict=True)),
        requested=sum(goal > 0 for goal in w),
        requested_known=sum(goal > 0 and p is not None for goal, p in zip(w, prices, strict=True)),
        frozen=len(s["held"]), skipped_new=len(s["skipped"]),
    )
    require(coverage["known"] + coverage["frozen"] + coverage["skipped_new"] == coverage["needed"], "COVERAGE_COUNT")
    failures = tuple(k for k in RULES if not limit[k])
    ref = {}
    if s["group"] == "complete" and s["end"] <= feed.STRICT_END:
        ref = compare_r138(s, balance, limit, gates["complete"]["admitted"])
    return DateCounts(s["end"], s["ready"], s["group"], gates, coverage, failures,
                      failures == ("frozen",) and any(s["delta"]), ref)


def read(root):
    rows = []
    try:
        prior_end = ""
        for s in feed.walk(root):
            require(s["end"] > prior_end and s["day"] < s["end"], "CALENDAR_ORDER")
            rows.append(observe(s))
            prior_end = s["end"]
    except Invalid as error:
        return rows, error.args[0]
    except (ValueError, KeyError, TypeError, ArithmeticError, RuntimeError, OSError) as error:
        return rows, "INPUT_" + type(error).__name__.upper()
    strict = sum(r.end <= feed.STRICT_END for r in rows)
    counts = (strict, len(rows) - strict)
    return rows, None if counts == tuple(WINDOW_COUNTS.values()) else "CALENDAR_COUNT"
