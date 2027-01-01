"""Ценовой шаг, комиссия и совместимость сохраненных ответов R205"""

from collections import Counter
from fractions import Fraction
from pathlib import Path
import sys

reviews = str(Path(__file__).resolve().parents[3])
if reviews not in sys.path:
    sys.path.insert(0, reviews)

from r205 import feed


RULES = ("bound", "no_fee", "nearest")
ALTERNATIVES = RULES[1:]
PRIMARY = 100
TARGET = Fraction(19, 20)


def _clamp(tick, limit, d):
    result = min(tick, limit) if d > 0 else max(tick, limit)
    return result if result > 0 else None


def _nearest(price):
    return int(price + Fraction(1, 2)) if price >= 0 else -int(-price + Fraction(1, 2))


def ticks(p, b):
    """Три правила цены на одном плане, без доступа к ответам"""
    feed.require(type(b) is int and 0 <= b <= 10_000, "бюджет")
    orders = {}
    for name, o in sorted(p["orders"].items()):
        bound = feed.boundary(o, b)
        m, limit, sent = (o[k] for k in ("m", "limit", "sent"))
        d = 1 if sent > 0 else -1
        numerator = (10_000 + d * b) * m
        fee_edge = Fraction(numerator, 10_000 + d * feed.FEE_BP)
        plain_tick = numerator // 10_000 if d > 0 else feed.ceiling(numerator, 10_000)
        prices = {
            "bound": bound,
            "no_fee": _clamp(plain_tick, limit, d),
            "nearest": _clamp(_nearest(fee_edge), limit, d),
        }
        true_rates = {k: feed.rate(o, price) if price is not None else None for k, price in prices.items()}
        excess = {
            k: max(feed.cost(o, price) - b * m, 0) * abs(sent) if price is not None else None
            for k, price in prices.items()
        }
        feed.require(
            bound is None or true_rates["bound"] <= b
            and (bound == limit or feed.rate(o, bound + d) > b),
            "граница шага",
        )
        orders[name] = {
            "side": "BUY" if d > 0 else "SELL",
            "sent": sent,
            "m": m,
            "limit": limit,
            "fee_edge_cents": str(fee_edge),
            **prices,
            "old_limit_binding": {k: price == limit for k, price in prices.items()},
            "rate_bp": {k: str(v) if v is not None else None for k, v in true_rates.items()},
            "excess_bp": {k: str(max(v - b, 0)) if v is not None else None for k, v in true_rates.items()},
            "excess_micros": excess,
        }
    return {"budget_bp": b, "orders": orders}


def _price_status(price, threshold, d):
    return "WITHIN" if threshold is not None and d * (price - threshold) <= 0 else "OUTSIDE"


def _diagnostic(c, b, ticket):
    try:
        execution_date, signal, book = (c[k] for k in ("execution", "signal", "book"))
        feed.require(
            book in feed.BOOKS and type(signal) is str and type(execution_date) is str
            and signal < execution_date and c["fills"].keys() == c["orders"].keys(),
            "фаза или состав ответа",
        )
        lines = list(feed.lines(c))
    except KeyError:
        raise ValueError("UNKNOWN нет ответа") from None

    orders = {}
    for row in lines:
        name, sent, q, m, price, fee = (row[k] for k in ("security", "sent", "q", "m", "price", "fee"))
        d = 1 if sent > 0 else -1
        feed.require(type(q) is int and abs(q) <= abs(sent) and q * sent >= 0, "количество ответа")
        weight = abs(q) * m * feed.CENT
        rate = cost = None
        if not q:
            feed.require(price is None and type(fee) is int and fee == 0, "отказ")
            cost = 0
            flags = dict.fromkeys(RULES, "REJECTED")
        else:
            feed.require(
                price is None or type(price) is int and price > 0 and d * (price - row["limit"]) <= 0,
                "цена ответа",
            )
            feed.require(fee is None or type(fee) is int and fee >= 0, "комиссия")
            if price is None or fee is None:
                flags = dict.fromkeys(RULES, "UNKNOWN")
            else:
                feed.require(fee == feed.FEE_BP * abs(q) * price, "комиссия ответа")
                rate = feed.rate(row, price)
                cost = feed.cost(row, price) * abs(q)
                terms = ticket["orders"][name]
                flags = {k: _price_status(price, terms[k], d) for k in RULES}
                feed.require((flags["bound"] == "WITHIN") == (rate <= b), "бюджет цены")
                feed.require(
                    flags["bound"] != "WITHIN" or all(status == "WITHIN" for status in flags.values()),
                    "порядок правил",
                )
        orders[name] = {
            "side": "BUY" if d > 0 else "SELL",
            "qty": q,
            "price": price,
            "weight": weight,
            "fee": fee,
            "cost_micros": cost,
            "rate_bp": str(rate) if rate is not None else None,
            "compatibility": flags,
            "changed_by": [k for k in ALTERNATIVES if flags[k] != flags["bound"]],
        }
    return {
        "budget_bp": b,
        "book": book,
        "signal": signal,
        "execution": execution_date,
        "phase": "PLAN_CLOSE_3" if execution_date >= feed.FIRST_SCENARIO else "MODEL",
        "orders": orders,
    }


def diagnostic(c, b):
    """Сравнить одну сохраненную цену исполнения с тремя пределами"""
    return _diagnostic(c, b, ticks(c, b))


def _coverage(rows):
    known = Counter()
    n = Counter()
    for r in rows:
        status = r["compatibility"]["bound"]
        n[status] += 1
        known[status] += r["weight"]
    weight = known.total()
    share = Fraction(known["WITHIN"], weight) if weight and not known["UNKNOWN"] else None
    return {
        "fills": n["WITHIN"] + n["OUTSIDE"] + n["UNKNOWN"],
        "refused": n["REJECTED"],
        "outside": n["OUTSIDE"],
        "unknown": n["UNKNOWN"],
        "weight": weight,
        "compatible_weight": known["WITHIN"],
        "incompatible_weight": known["OUTSIDE"],
        "unknown_weight": known["UNKNOWN"],
        "share": str(share) if share is not None else None,
    }


def _top(rows, field):
    weights, counts = Counter(), Counter()
    for row in rows:
        weights[row[field]] += row["weight"]
        counts[row[field]] += 1
    return [
        {"key": key, "weight": weight, "rows": counts[key]}
        for key, weight in sorted(weights.items(), key=lambda item: (-item[1], item[0]))[:3]
    ]


def _plans_summary(orders):
    result = {}
    for rule in ALTERNATIVES:
        extremes = [Fraction(r["excess_bp"][rule]) for r in orders if r["excess_bp"][rule] is not None]
        result[rule] = {
            "different_limits": sum(r[rule] != r["bound"] for r in orders),
            "over_budget": sum((r["excess_micros"][rule] or 0) > 0 for r in orders),
            "max_excess_bp": str(max(extremes)) if extremes else None,
            "max_excess_micros": max((r["excess_micros"][rule] or 0 for r in orders), default=0),
        }
    return {
        "orders": len(orders),
        "old_limit_binding": sum(r["old_limit_binding"]["bound"] for r in orders),
        "blocked": sum(r["bound"] is None for r in orders),
        "alternatives": result,
    }


def _book_summary(rows, plan_orders):
    stats = _coverage(rows)
    incompatible = [r for r in rows if r["compatibility"]["bound"] == "OUTSIDE"]
    dates = _top(incompatible, "execution")
    incompatible_weight = stats["incompatible_weight"]
    share = stats["share"]
    gap = max(TARGET - Fraction(share), 0) if share is not None else None
    shifts = {}
    for rule in ALTERNATIVES:
        moved = [r for r in rows if rule in r["changed_by"]]
        changed_weight = sum(r["weight"] for r in moved)
        shifts[rule] = {
            "rows": len(moved),
            "weight": changed_weight,
            "share": (
                str(Fraction(stats["compatible_weight"] + changed_weight, stats["weight"]))
                if share is not None else None
            ),
            "top_dates": _top(moved, "execution"),
            "top_securities": _top(moved, "security"),
        }
    return stats | {
        "meets_95": None if share is None else not gap,
        "shortfall": str(gap) if gap is not None else None,
        "top_dates": dates,
        "top_securities": _top(incompatible, "security"),
        "largest_date_share_incompatible": (
            str(Fraction(dates[0]["weight"], incompatible_weight))
            if dates and not stats["unknown_weight"] else None
        ),
        "by_side": {side: _coverage([r for r in rows if r["side"] == side]) for side in ("BUY", "SELL")},
        "by_phase": {
            phase: _coverage([r for r in rows if r["phase"] == phase])
            for phase in ("MODEL", "PLAN_CLOSE_3")
        },
        "status_changes": shifts,
        "changed_by_both": sum(len(r["changed_by"]) == len(ALTERNATIVES) for r in rows),
        "plans": _plans_summary(plan_orders),
    }


def study():
    """Построить все лимиты до чтения ответов и свести известные цены"""
    plans = feed.plans()
    limits = {b: {key: ticks(p, b) for key, p in plans.items()} for b in feed.BUDGETS}
    replies = feed.replies()
    feed.require(len(plans) == 36 and plans.keys() == replies.keys(), "состав пакетов")
    joined = {key: feed.combine(plans[key], replies[key]) for key in sorted(plans)}
    cases, by_budget = {}, {}
    for b in feed.BUDGETS:
        rows = {book: [] for book in feed.BOOKS}
        plan_orders = {book: [] for book in feed.BOOKS}
        for key, c in joined.items():
            ticket = limits[b][key]
            result = _diagnostic(c, b, ticket)
            book, execution, phase = (result[k] for k in ("book", "execution", "phase"))
            plan_orders[book].extend(ticket["orders"].values())
            rows[book].extend(o | {"execution": execution, "phase": phase, "security": name}
                              for name, o in result["orders"].items())
            if b == PRIMARY:
                cases[key] = {"ticks": ticket, "diagnostic": result}
        by_budget[str(b)] = {book: _book_summary(rows[book], plan_orders[book]) for book in feed.BOOKS}

    primary = by_budget[str(PRIMARY)]
    meets = [v["meets_95"] for v in primary.values()]
    status = "FAIL" if False in meets else "UNKNOWN" if None in meets else "PASS"
    return {"cases": cases, "summary": {"primary_budget_bp": PRIMARY, "primary_status": status, "by_budget": by_budget}}
