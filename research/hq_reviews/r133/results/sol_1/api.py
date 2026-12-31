"""Инструкции по сохраненным долям на момент сигнала"""

from math import fsum, isfinite

from r131.results.sol_2.api import FEE, align
from r133.results.sol_1.example import demo


WEIGHT_TOL = 1e-10
NAV_TOL = 1e-9
NAME_LIMIT = 0.1
STOCK_LIMIT = 0.8


class Invalid(ValueError):
    """Проверяемое несоответствие плана"""


def number(value):
    if type(value) not in (int, float):
        raise Invalid("INVALID_NUMBER")
    try:
        valid = isfinite(value)
    except OverflowError:
        valid = False
    if not valid:
        raise Invalid("INVALID_NUMBER")
    return float(value)


def unavailable(status, reason):
    return {"public": {"buys": None, "sells": None, "exits": None, "status": status},
            "private": {"reason": reason}}


def instruction(old_key, key, held, target, nav, exiting=False):
    change = target - held
    nominal = abs(change)
    if not all(isfinite(weight * nav) for weight in (held, target, nominal)):
        raise Invalid("NONFINITE_NOTIONAL")
    if exiting:
        action = "EXIT"
    elif change > 0:
        action = "BUY"
    elif change < 0:
        action = "SELL"
    else:
        action = "HOLD"
    return {
        "previous": old_key, "current": key, "action": action,
        "held": held, "target": target, "change": change, "notional": nominal,
        "held_usd": held * nav, "target_usd": target * nav, "notional_usd": nominal * nav,
        "fee": FEE * nominal, "fee_usd": FEE * nominal * nav,
        "quantity": None, "quantity_reason": "NOMINAL_PRICE_NOT_IN_SIGNAL",
    }


def plan(job, order, positions):
    """Вернуть обезличенные счетчики и локальные инструкции в долях и USD"""
    if job is None or order is None or positions is None:
        return unavailable("UNKNOWN", "INPUT_ABSENT")
    if not all(isinstance(value, dict) for value in (job, order, positions)):
        return unavailable("STOP", "INPUT_STRUCTURE")
    if (
        order.get("x") is None or order.get("nav") is None or job.get("keys") is None
        or job.get("links") is None or any(value is None for value in positions.values())
    ):
        return unavailable("UNKNOWN", "SIGNAL_VALUE_ABSENT")
    if isinstance(order["x"], (tuple, list)) and any(value is None for value in order["x"]):
        return unavailable("UNKNOWN", "TARGET_VALUE_ABSENT")

    try:
        return _plan(job, order, positions)
    except Invalid as exc:
        return unavailable("STOP", str(exc))
    except (ValueError, KeyError, TypeError, ArithmeticError):
        return unavailable("STOP", "INVALID_COMPOSITION_OR_POSITIONS")


def _plan(job, order, positions):
    nav = number(order["nav"])
    if nav <= 0:
        raise Invalid("NONPOSITIVE_NAV")
    c, e = align(job, positions)
    raw = order["x"]
    if not isinstance(raw, (tuple, list)) or len(raw) != len(c):
        raise Invalid("TARGET_SHAPE")
    x = tuple(number(value) for value in raw)
    if any(value < 0 for value in x):
        raise Invalid("NEGATIVE_TARGET")
    keys, links = job["keys"], job["links"]
    connected = set(links.values())
    moves = [instruction(links.get(key), key, held, target, nav)
             for key, held, target in zip(keys, c, x, strict=True)]
    exits = [instruction(key, None, number(held), 0.0, nav, exiting=True)
             for key, held in positions.items() if key not in connected and held > 0]
    purchases = [row for row in moves if row["action"] == "BUY"]
    sales = [row for row in moves if row["action"] == "SELL"] + exits
    buys = fsum(row["notional"] for row in purchases)
    sells = fsum(row["notional"] for row in sales)
    turnover = fsum((buys, sells))
    if not isfinite(turnover * nav):
        raise Invalid("NONFINITE_NOTIONAL")
    fee = FEE * turnover
    remaining_capital = 1 - fee
    stock = fsum(x)
    name_cap = NAME_LIMIT * remaining_capital
    stock_cap = STOCK_LIMIT * remaining_capital
    excess = max(0.0, max(x, default=0.0) - name_cap, stock - stock_cap)
    if remaining_capital <= 0 or excess > WEIGHT_TOL:
        raise Invalid("POST_FEE_LIMIT")
    for field, measured in (("turnover", turnover), ("fee", fee), ("exit", e)):
        if field in order and order[field] is not None and abs(number(order[field]) - measured) > WEIGHT_TOL:
            raise Invalid("SAVED_" + field.upper())

    before = 1 - fsum(positions.values())
    after = remaining_capital - stock
    cash_error = abs(fsum((before, sells, -buys, -fee)) - after)
    if after < 0 or cash_error > WEIGHT_TOL:
        raise Invalid("CASH_BALANCE")
    cash = {
        "before": before, "after": after, "before_usd": before * nav, "after_usd": after * nav,
        "known_spendable": None, "spendable_reason": "MODEL_CASH_IS_NOT_SETTLEMENT_EVIDENCE",
    }
    limits = {
        "name_cap": name_cap, "stock_cap": stock_cap, "stock_target": stock, "excess": excess,
        "name_at_cap": sum(abs(value - name_cap) <= WEIGHT_TOL for value in x),
        "stock_at_cap": abs(stock - stock_cap) <= WEIGHT_TOL,
    }
    totals = {
        "buy_notional": buys, "sell_notional": sells, "turnover": turnover, "exit": e, "fee": fee,
        "buy_usd": buys * nav, "sell_usd": sells * nav, "turnover_usd": turnover * nav,
        "exit_usd": e * nav, "exit_fee_usd": FEE * e * nav, "fee_usd": fee * nav,
        "nav_after_fee_usd": remaining_capital * nav,
    }
    return {
        "public": {"buys": len(purchases), "sells": len(sales), "exits": len(exits), "status": "OK"},
        "private": {
            "nav": nav, "previous_positions": dict(positions), "cash": cash, "limits": limits,
            "moves": moves, "exits": exits, "totals": totals, "cash_error": cash_error,
        },
    }
