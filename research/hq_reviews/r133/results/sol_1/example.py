"""Полностью вымышленная демонстрация учета в целых акциях"""

from dataclasses import dataclass, replace
from decimal import Decimal


D = Decimal
FEE = D("0.0003")
ZERO = D("0")
SALE_DUE = "2001-02-02"
RIGHT_DUE = "2001-02-05"


@dataclass(frozen=True)
class Claim:
    key: str
    kind: str
    amount: Decimal
    due: str


@dataclass(frozen=True)
class State:
    cash: Decimal
    shares: dict
    claims: tuple = ()


def usd(value):
    return format(value, "f")


def mark(state, prices):
    return sum((prices[key] * quantity for key, quantity in state.shares.items()), start=ZERO)


def value(state, prices):
    return state.cash + mark(state, prices) + sum((claim.amount for claim in state.claims), start=ZERO)


def snapshot(state, prices):
    sale = sum((c.amount for c in state.claims if c.kind == "SALE"), start=ZERO)
    rights = sum((c.amount for c in state.claims if c.kind == "RIGHT"), start=ZERO)
    return {
        "shares": dict(state.shares),
        "prices_usd": {key: usd(prices[key]) for key in state.shares},
        "stock_usd": usd(mark(state, prices)),
        "cash_usd": usd(state.cash),
        "pending_sales_usd": usd(sale),
        "rights_usd": usd(rights),
        "nav_usd": usd(value(state, prices)),
        "claims": [{"id": c.key, "kind": c.kind, "amount_usd": usd(c.amount), "scheduled": c.due,
                    "credited": None, "credit_status": "UNKNOWN"} for c in state.claims],
    }


def targets(nav, prices, weights, positions):
    rows = []
    for key, weight in weights.items():
        budget = nav * weight
        quantity = int(budget // prices[key])
        rows.append({
            "issue": key, "price_usd": usd(prices[key]), "weight": usd(weight), "budget_usd": usd(budget),
            "held": positions.get(key, 0), "desired": quantity, "change": quantity - positions.get(key, 0),
        })
    return rows


def sell_all(state, key, price, due):
    shares = dict(state.shares)
    quantity = shares.pop(key)
    gross = quantity * price
    fee = gross * FEE
    claim = Claim("SALE_1", "SALE", gross - fee, due)
    return replace(state, shares=shares, claims=(*state.claims, claim)), {
        "issue": key, "quantity": quantity, "gross_usd": usd(gross), "fee_usd": usd(fee),
        "pending_usd": usd(claim.amount), "scheduled": due, "cash_added_usd": "0", "status": "DEFERRED",
    }


def buy(state, key, quantity, price):
    gross = quantity * price
    fee = gross * FEE
    total = gross + fee
    affordable = state.cash >= total
    row = {
        "issue": key, "quantity": quantity, "gross_usd": usd(gross), "fee_usd": usd(fee),
        "required_usd": usd(total), "cash_before_usd": usd(state.cash),
        "shortage_usd": usd(max(total - state.cash, ZERO)),
        "status": "OK" if affordable else "STOP",
    }
    if not affordable:
        return state, {**row, "reason": "SPENDABLE_CASH", "cash_after_usd": usd(state.cash)}
    shares = dict(state.shares)
    shares[key] = shares.get(key, 0) + quantity
    return replace(state, cash=state.cash - total, shares=shares), {
        **row, "cash_after_usd": usd(state.cash - total),
    }


def credit(state, day, confirmations):
    """Перенести в кассу только подтвержденные суммы с наступившим сроком"""
    cash = state.cash
    waiting = []
    posted = []
    for claim in state.claims:
        if claim.due <= day and claim.key in confirmations:
            cash += claim.amount
            posted.append({"id": claim.key, "kind": claim.kind, "amount_usd": usd(claim.amount), "day": day})
        else:
            waiting.append(claim)
    return replace(state, cash=cash, claims=tuple(waiting)), posted


def demo():
    """Два точных перехода без внешних входов, доступные для публикации"""
    old, held, new, later = "DEMO_OLD", "DEMO_KEEP", "DEMO_NEW", "DEMO_NEXT"
    prices_1 = {old: D("100.00"), held: D("12.00"), new: D("60.00"), later: D("55.00")}
    prices_2 = {held: D("12.50"), new: D("61.00"), later: D("55.00")}
    initial = State(D("85.00"), {old: 5, held: 5})
    measured_held = initial.shares[old]
    per_share = D("1.20")
    right = Claim("RIGHT_1", "RIGHT", measured_held * per_share, RIGHT_DUE)
    entitled = replace(initial, claims=(right,))
    budgets_1 = targets(value(entitled, prices_1), prices_1, {old: ZERO, held: D("0.10"), new: D("0.10")},
                        entitled.shares)
    sold, sale = sell_all(entitled, old, prices_1[old], SALE_DUE)
    closing_1, purchase_1 = buy(sold, new, budgets_1[-1]["change"], prices_1[new])
    extra = targets(value(entitled, prices_1), prices_1, {later: D("0.09")}, closing_1.shares)[0]
    _, denied = buy(closing_1, later, extra["change"], prices_1[later])

    opening_2, posted = credit(closing_1, SALE_DUE, {"SALE_1"})
    budgets_2 = targets(value(opening_2, prices_2), prices_2,
                        {held: D("0.10"), new: D("0.10"), later: D("0.09")}, opening_2.shares)
    closing_2, purchase_2 = buy(opening_2, later, budgets_2[-1]["change"], prices_2[later])
    return {
        "scope": "SYNTHETIC_ONLY",
        "currency": "USD",
        "rules": {
            "fee_rate": usd(FEE), "money_arithmetic": "EXACT_DECIMAL_WITHOUT_CENT_ROUNDING",
            "whole_shares": "FLOOR_TARGET_NAV_DIVIDED_BY_PRICE",
            "sale_credit": "SEPARATE_CONFIRMATION_AT_OR_AFTER_ARTIFICIAL_DATE",
            "right_credit": "SEPARATE_CONFIRMATION_AT_OR_AFTER_ARTIFICIAL_DATE",
            "sale_scheduled": SALE_DUE, "right_scheduled": RIGHT_DUE,
        },
        "steps": [
            {
                "day": "2001-02-01", "before": snapshot(initial, prices_1), "after_entitlement": snapshot(entitled, prices_1),
                "right": {"id": right.key, "issue": old, "old_quantity": measured_held, "rate_usd": usd(per_share),
                          "amount_usd": usd(right.amount), "scheduled": right.due, "credit_status": "UNKNOWN"},
                "targets": budgets_1, "sale": sale, "purchase": purchase_1,
                "rejected_extension": {"target": extra, **denied},
                "after": snapshot(closing_1, prices_1),
            },
            {
                "day": SALE_DUE, "before": snapshot(closing_1, prices_2),
                "credited": posted, "after_credit": snapshot(opening_2, prices_2),
                "targets": budgets_2, "purchase": purchase_2, "after": snapshot(closing_2, prices_2),
            },
        ],
    }
