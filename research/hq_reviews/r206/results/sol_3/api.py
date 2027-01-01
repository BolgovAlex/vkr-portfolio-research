"""Денежное обеспечение двух ценовых правил на сигнале"""

from collections import Counter
from fractions import Fraction
from pathlib import Path
import sys


reviews = str(Path(__file__).resolve().parents[3])
if reviews not in sys.path:
    sys.path.insert(0, reviews)

from r206 import feed


PASS, UNKNOWN = "PASS", "UNKNOWN"


def _need(p, key):
    value = p.get(key)
    if value is None:
        raise ValueError("UNKNOWN не хватает поля плана")
    return value


def _integer(p, key):
    value = _need(p, key)
    feed.require(type(value) is int and value >= 0, "сумма плана")
    return value


def _policy(orders, allocations, bounds, available, budget):
    totals = Counter()
    blocked = []
    for name, row in orders.items():
        qty = abs(row["sent"])
        amount, bound = allocations[name], bounds[name]
        risk = feed.risk(row, bound)
        old_risk = feed.risk(row, row["limit"])
        effective = min(amount, old_risk)
        unit_remainder = effective % qty
        cent_unused = effective - unit_remainder - risk
        feed.require(cent_unused >= 0, "лимит не укладывается в назначение строки")
        totals["old_limit_unused"] += amount - effective
        totals["share_remainder"] += unit_remainder
        totals["cent_unused"] += cent_unused
        totals["allocated"] += amount
        if bound is None:
            blocked.append(name)
            continue

        fee = qty * bound * feed.FEE_BP
        side = "buy" if row["sent"] > 0 else "sell"
        totals[f"{side}_risk"] += risk
        totals[f"{side}_fee_at_limit"] += fee
        totals[f"{side}_gross_at_limit"] += qty * bound * feed.CENT
        if risk > 0:
            totals["fee_risk"] += fee
            totals["price_risk"] += risk - fee
        totals["reserve"] += feed.reserve(row, bound)

    reserve = totals["reserve"]
    slack = available - reserve
    worst = totals["buy_risk"] + totals["sell_risk"]
    unused = budget - worst
    allocation_gap = budget - totals["allocated"]
    proceeds = totals["sell_gross_at_limit"] - totals["sell_fee_at_limit"]
    feed.require(
        slack >= 0 and unused >= 0
        and reserve == totals["buy_gross_at_limit"] + totals["buy_fee_at_limit"]
        and worst == totals["price_risk"] + totals["fee_risk"]
        and unused == allocation_gap + totals["old_limit_unused"]
        + totals["share_remainder"] + totals["cent_unused"],
        "баланс резерва и допустимого расхода",
    )
    return {
        "reserve": reserve,
        "slack": slack,
        "buy_gross_at_limit": totals["buy_gross_at_limit"],
        "buy_fee_at_limit": totals["buy_fee_at_limit"],
        "sell_gross_at_limit": totals["sell_gross_at_limit"],
        "sell_fee_at_limit": totals["sell_fee_at_limit"],
        "sale_net_at_limit": proceeds,
        "slack_if_sales_counted": slack + proceeds,
        "worst": worst,
        "buy_risk": totals["buy_risk"],
        "sell_risk": totals["sell_risk"],
        "price_risk": totals["price_risk"],
        "fee_risk": totals["fee_risk"],
        "unused": unused,
        "allocated": totals["allocated"],
        "allocation_gap": allocation_gap,
        "old_limit_unused": totals["old_limit_unused"],
        "share_remainder": totals["share_remainder"],
        "cent_unused": totals["cent_unused"],
        "blocked": blocked,
    }


def cash(p):
    """Сверяет резерв и худший расход, используя только план"""
    feed.require(type(p) is dict, "формат плана")
    result = {"cash": None, "budget": None, "equal": None, "common": None}
    try:
        original, original_slack = _integer(p, "reserve"), _integer(p, "slack")
        available = original + original_slack
        result.update(cash=available, original_reserve=original, original_slack=original_slack)
        budget, common_bp = _integer(p, "budget"), _integer(p, "common_bp")
        result.update(budget=budget, common_bp=common_bp)
        feed.require(
            budget == feed.allowance(p) and common_bp <= 10_000,
            "бюджет плана",
        )
        orders = _need(p, "orders")
        feed.require(type(orders) is dict, "формат заявок")
        per, remainder = divmod(budget, len(orders)) if orders else (None, None)
        equal_money, equal_bounds, common_money, common_bounds = {}, {}, {}, {}
        for name, row in orders.items():
            feed.require(type(row) is dict, "формат заявки")
            for key in ("sent", "m", "limit"):
                _need(row, key)
            equal_money[name] = per
            equal_bounds[name] = feed.cap(row, per)
            amount = abs(row["sent"]) * row["m"] * common_bp
            common_money[name] = amount
            common_bounds[name] = row["common"]
            feed.require(common_bounds[name] == feed.cap(row, amount), "общий предел цены")

        feed.require(
            sum(feed.reserve(row, row["limit"]) for row in orders.values()) == original,
            "исходный резерв",
        )
        equal = _policy(orders, equal_money, equal_bounds, available, budget)
        common = _policy(orders, common_money, common_bounds, available, budget)
        equal.update(per_order_budget=per, division_remainder=remainder)
        return dict(
            result,
            status=PASS,
            equal=equal,
            common=common,
            slack_delta=equal["slack"] - common["slack"],
        )
    except KeyError:
        return dict(result, status=UNKNOWN, reason="не хватает поля заявки")
    except ValueError as exc:
        status, _, reason = str(exc).partition(" ")
        if status != UNKNOWN:
            raise
        return dict(result, status=status, reason=reason)


def _mean(values, divisor):
    return str(Fraction(sum(values), len(values) * divisor)) if values else None


def _book(rows):
    known = [row for row in rows if row["status"] == PASS]
    forms = {}
    for rule in ("equal", "common"):
        policies = [row[rule] for row in known]
        mean_usd = {
            field: _mean([p[field] for p in policies], feed.USD)
            for field in (
                "reserve", "slack", "sell_risk", "unused", "allocation_gap",
                "old_limit_unused", "share_remainder", "cent_unused",
            )
        }
        fractions = [
            Fraction(row[rule]["sell_risk"], row["budget"]) for row in known if row["budget"]
        ]
        forms[rule] = {
            "mean_usd": mean_usd,
            "mean_sell_budget_share": str(sum(fractions, Fraction()) / len(fractions)) if fractions else None,
            "sell_budget_share_cases": len(fractions),
        }
    return {"plans": len(rows), "known": len(known), "rules": forms}


def _largest(cases):
    known = {key: row for key, row in cases.items() if row["status"] == PASS}
    if not known:
        return {"max_slack_gap": None, "max_overstated_slack": None, "slack_order": {}}
    key, widest = max(known.items(), key=lambda item: abs(item[1]["slack_delta"]))
    inflated = {}
    for rule in ("equal", "common"):
        id_, row = max(known.items(), key=lambda item: item[1][rule]["sale_net_at_limit"])
        policy = row[rule]
        inflated[rule] = {
            "id": id_,
            "overstatement": policy["sale_net_at_limit"],
            "slack": policy["slack"],
            "slack_if_sales_counted": policy["slack_if_sales_counted"],
        }
    return {
        "max_slack_gap": {
            "id": key,
            "equal_minus_common": widest["slack_delta"],
            "equal": widest["equal"],
            "common": widest["common"],
        },
        "max_overstated_slack": inflated,
        "slack_order": dict(Counter(
            "equal" if row["slack_delta"] > 0 else "common" if row["slack_delta"] < 0 else "same"
            for row in known.values()
        )),
    }


def study():
    plans = feed.plans()
    cases = {key: cash(p) for key, p in sorted(plans.items())}
    summary = {
        "plans": len(cases),
        "by_book": {
            book: _book([row for key, row in cases.items() if plans[key]["book"] == book])
            for book in feed.BOOKS
        },
        **_largest(cases),
    }
    return {"cases": cases, "summary": summary}
