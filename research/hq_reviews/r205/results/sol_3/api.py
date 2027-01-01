"""Резерв покупок по данным сигнала и заданному бюджету"""

from fractions import Fraction
from pathlib import Path
import sys


reviews = str(Path(__file__).resolve().parents[3])
if reviews not in sys.path:
    sys.path.insert(0, reviews)

from r205 import feed


PRIMARY = 100
PASS, BLOCK, UNKNOWN = "PASS", "BLOCK", "UNKNOWN"


def _need(p, key):
    value = p.get(key)
    if value is None:
        raise ValueError("UNKNOWN не хватает поля плана")
    return value


def _integer(p, key):
    value = _need(p, key)
    feed.require(type(value) is int and value >= 0, "сумма плана")
    return value


def _purchase(o, bound):
    sent, limit = o["sent"], o["limit"]
    original = feed.reserve(o, limit)
    reserve = feed.reserve(o, bound)
    nominal = 0 if bound is None else sent * bound * feed.CENT
    return {
        "sent": sent,
        "m": o["m"],
        "limit": limit,
        "bound": bound,
        "status": BLOCK if bound is None else PASS,
        "original": original,
        "reserve": reserve,
        "original_fee": original - sent * limit * feed.CENT,
        "fee": reserve - nominal,
        "released": original - reserve,
    }


def funding(p, b):
    """Пересчитывает резерв при неизменных количествах покупок"""
    feed.require(type(p) is dict, "формат плана")
    feed.require(type(b) is int and 0 <= b <= 10_000, "бюджет")
    result = dict.fromkeys(("cash", "original", "reserve", "released", "slack"))
    result["budget_bp"] = b
    try:
        original, original_slack, start = (_integer(p, key) for key in ("reserve", "slack", "start"))
        cash = original + original_slack
        result.update(cash=cash, original=original, original_slack=original_slack)
        orders = _need(p, "orders")
        feed.require(type(orders) is dict, "формат заявок")
        buys = {}
        for name, row in sorted(orders.items()):
            feed.require(type(row) is dict, "формат заявки")
            for key in ("sent", "m", "limit"):
                _need(row, key)
            bound = feed.boundary(row, b)
            if row["sent"] > 0:
                buys[name] = _purchase(row, bound)
        feed.require(sum(row["original"] for row in buys.values()) == original, "исходный резерв")
    except KeyError:
        return dict(result, status=UNKNOWN, reason="не хватает поля заявки")
    except ValueError as exc:
        status, _, reason = str(exc).partition(" ")
        if status != UNKNOWN:
            raise
        return dict(result, status=status, reason=reason)

    reserve = sum(row["reserve"] for row in buys.values())
    released = original - reserve
    released_fee = sum(row["original_fee"] - row["fee"] for row in buys.values())
    blocked = [name for name, row in buys.items() if row["status"] == BLOCK]
    return dict(
        result,
        status=BLOCK if blocked else PASS,
        reserve=reserve,
        released=released,
        slack=cash - reserve,
        released_nominal=released - released_fee,
        released_fee=released_fee,
        released_bp=str(Fraction(released * 10_000, start)) if start else None,
        blocked=blocked,
        orders=buys,
    )


def _max_example(rows):
    known = [(key, row) for key, row in rows.items() if row["status"] != UNKNOWN]
    if not known:
        return None
    key, row = max(known, key=lambda pair: pair[1]["released"])
    return {
        "id": key,
        "budget_bp": row["budget_bp"],
        "cash": row["cash"],
        "original": row["original"],
        "reserve": row["reserve"],
        "original_slack": row["original_slack"],
        "slack": row["slack"],
        "released": row["released"],
        "released_bp": row["released_bp"],
        "released_nominal": row["released_nominal"],
        "released_fee": row["released_fee"],
        "fee_share": str(Fraction(row["released_fee"], row["released"])) if row["released"] else None,
    }


def _slack_counts(rows):
    known = [row for row in rows if row["status"] != UNKNOWN]
    positive = [row for row in known if row["original_slack"] > 0]
    zero = [row for row in known if row["original_slack"] == 0]
    return {
        "plans": len(rows),
        "unknown": len(rows) - len(known),
        "positive_original_slack": len(positive),
        "slack_doubled": sum(row["slack"] >= 2 * row["original_slack"] for row in positive),
        "zero_original_slack": len(zero),
        "zero_to_positive_slack": sum(row["slack"] > 0 for row in zero),
        "blocked_buy_orders": sum(len(row["blocked"]) for row in known),
    }


def _book_budget(rows):
    stats = _slack_counts(list(rows.values()))
    known = [row for row in rows.values() if row["status"] != UNKNOWN]
    rates = [Fraction(row["released_bp"]) for row in known if row["released_bp"] is not None]
    return dict(
        stats,
        released_positive=sum(row["released"] > 0 for row in known),
        mean_released_usd=str(Fraction(sum(row["released"] for row in known), len(known) * feed.USD))
        if known else None,
        mean_released_bp=str(sum(rates, Fraction(0)) / len(known)) if rates and len(rates) == len(known)
        else None,
        maximum=_max_example(rows),
    )


def study():
    plans = feed.plans()
    by_book = {book: {} for book in feed.BOOKS}
    cases = {}
    grid_max = None
    for b in feed.BUDGETS:
        rows = {key: funding(plan, b) for key, plan in sorted(plans.items())}
        if b == PRIMARY:
            cases = rows
        for book in feed.BOOKS:
            book_rows = {key: row for key, row in rows.items() if plans[key]["book"] == book}
            by_book[book][str(b)] = _book_budget(book_rows)
        best = _max_example(rows)
        if best is not None and (grid_max is None or best["released"] > grid_max["released"]):
            grid_max = best
    summary = {
        "primary_budget_bp": PRIMARY,
        "at_primary": _slack_counts(list(cases.values())),
        "by_book": by_book,
        "max_at_primary": _max_example(cases),
        "max_on_grid": grid_max,
    }
    return {"cases": cases, "summary": summary}
