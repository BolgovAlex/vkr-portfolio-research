"""Датированный учебный переход, согласованный со стыком R103"""

import json
from datetime import date


CENT = 10_000
STATE_FIELDS = {"cash", "sale", "right", "old"}
SIGNAL_FIELDS = {"month", "h", "b", "mark_a", "mark_b"}
LATER_FIELDS = {"month", "price_a", "price_b", "unit_a", "unit_b"}
FILL_FIELDS = {"submitted", "filled", "reserve", "paid", "sale", "fee"}


def reject(key, status="STOP"):
    raise ValueError(f"{status} {key}")


def fields(mapping, names, key):
    if mapping is None:
        reject(key, "UNKNOWN")
    if not isinstance(mapping, dict) or mapping.keys() != names:
        reject(key)


def integer(value, key, minimum=0):
    if value is None:
        reject(key, "UNKNOWN")
    if type(value) is not int or (minimum is not None and value < minimum):
        reject(key)
    return value


def vector(value, key, minimum=0):
    if value is None:
        reject(key, "UNKNOWN")
    if type(value) is not tuple or len(value) != 2:
        reject(key)
    return tuple(integer(v, f"{key}/{k}", minimum) for k, v in zip(("A", "B"), value, strict=True))


def month(value, key):
    if value is None:
        reject(key, "UNKNOWN")
    if not isinstance(value, str) or len(value) != 7:
        reject(key)
    try:
        normalized = date.fromisoformat(value+"-01").isoformat()[:7]
    except ValueError:
        reject(key)
    if normalized != value:
        reject(key)
    return value


def callback(function, key):
    if function is None:
        reject(key, "UNKNOWN")
    if not callable(function):
        reject(key)
    return function


def state_values(state):
    fields(state, STATE_FIELDS, "state")
    cash, sale, right = (integer(state[name], f"state/{name}") for name in ("cash", "sale", "right"))
    return cash, sale, right, vector(state["old"], "state/old")


def save_state(state):
    state_values(state)
    return json.dumps(state, sort_keys=True, separators=(",", ":"), allow_nan=False)


def load_state(text):
    if text is None:
        reject("checkpoint", "UNKNOWN")
    try:
        state = json.loads(text)
    except (ValueError, TypeError):
        reject("checkpoint")
    fields(state, STATE_FIELDS, "checkpoint/state")
    if type(state["old"]) is list:
        state["old"] = tuple(state["old"])
    elif state["old"] is not None:
        reject("checkpoint/state/old")
    state_values(state)
    return state


def checked_fill(result, old, destination, cash, prices):
    """Проверить связь заявок и денежных сумм с предъявленными исполнениями"""
    fields(result, FILL_FIELDS, "fill")
    submitted = vector(result["submitted"], "fill/submitted", None)
    filled = vector(result["filled"], "fill/filled", None)
    reserve, paid, sale, fee = (integer(result[name], f"fill/{name}") for name in ("reserve", "paid", "sale", "fee"))
    if not paid <= reserve <= cash:
        reject("fill/reserve_or_paid")
    if bool(reserve) != any(n > 0 for n in submitted):
        reject("fill/reserve_without_buy_or_missing")
    for symbol, position, goal, request, executed in zip(("A", "B"), old, destination, submitted, filled, strict=True):
        change = goal-position
        if not (request == change if change < 0 else 0 <= request <= change):
            reject(f"fill/submitted/{symbol}")
        if executed not in (0, request) or position + executed < 0:
            reject(f"fill/filled/{symbol}")
    bought = sum(max(q, 0)*p*CENT for q, p in zip(filled, prices, strict=True))
    sold = sum(max(-q, 0)*p*CENT for q, p in zip(filled, prices, strict=True))
    if paid < bought or (not bought and paid):
        reject("fill/paid")
    if sale > sold:
        reject("fill/sale")
    if fee != (paid-bought)+(sold-sale) or 10_000*(paid-bought) != 3*bought or 10_000*(sold-sale) != 3*sold:
        reject("fill/fee")
    return submitted, filled, reserve, paid, sale, fee


def step(state, signal, later, model, target, accrue, available, fill):
    cash, sale, right, old = state_values(state)
    fields(signal, SIGNAL_FIELDS, "signal")
    signal_month = month(signal["month"], "signal/month")
    if model is None:
        reject("model", "UNKNOWN")
    if model not in ("H", "B", "M"):
        reject("model")
    code_field = "b" if model == "B" else "h"
    codes = signal[code_field]
    if codes is None:
        reject(f"signal/{code_field}", "UNKNOWN")
    if not isinstance(codes, str) or len(codes) != 2 or any(c not in "UND" for c in codes):
        reject(f"signal/{code_field}")
    marks = tuple(integer(signal[f"mark_{s}"], f"signal/mark_{s}", 1) for s in ("a", "b"))
    if marks != (1000, 2000):
        reject("signal/marks")

    opening = integer(callback(available, "available")(cash, sale, right), "available")
    if opening != cash + sale + right:
        reject("available/conservation")
    nav_before = opening + sum(q*mark*CENT for q, mark in zip(old, marks, strict=True))
    if not nav_before:
        reject("nav_before")
    destination = vector(callback(target, "target")(nav_before, old, codes), "target")

    fields(later, LATER_FIELDS, "later")
    if month(later["month"], "later/month") != signal_month:
        reject("later/month")
    units = tuple(integer(later[f"unit_{s}"], f"later/unit_{s}") for s in ("a", "b"))
    prices = tuple(integer(later[f"price_{s}"], f"later/price_{s}", 1) for s in ("a", "b"))
    earned = integer(callback(accrue, "accrue")(old, units), "accrue")
    submitted, filled, reserve, paid, sale, fee = checked_fill(
        callback(fill, "fill")(old, destination, opening, prices), old, destination, opening, prices
    )

    positions = tuple(q+delta for q, delta in zip(old, filled, strict=True))
    next_state = dict(cash=opening-paid, sale=sale, right=earned, old=positions)
    nav_after = next_state["cash"]+sale+earned+sum(q*mark*CENT for q, mark in zip(positions, marks, strict=True))
    change_at_marks = sum(q*(mark-price)*CENT for q, mark, price in zip(filled, marks, prices, strict=True))
    if nav_after-nav_before != earned-fee+change_at_marks:
        reject("account/nav_conservation")
    detail = dict(nav_before=nav_before, opening=opening, target=destination, submitted=submitted,
                  filled=filled, reserve=reserve, paid=paid, sale=sale, fee=fee, earned=earned, nav_after=nav_after)
    return next_state, detail
