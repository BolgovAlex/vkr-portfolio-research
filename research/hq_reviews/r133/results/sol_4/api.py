"""Локальный ответ о целых покупках и старой единице R133"""

from collections import Counter
from functools import cache
from fractions import Fraction

ZERO = Fraction(0)
FEE = Fraction(3, 10_000)
END = "2021-12-31"
MONEY_FIELDS = ("cash", "unpriced", "rounding", "whole", "buy_fee", "reserve")


@cache
def _calendar():
    from r130.results.sol_2.study import calendar

    return calendar(END)


def _text(number):
    return str(number) if number is not None else None


def _nav(order):
    try:
        if isinstance(order["nav"], bool):
            raise ValueError
        value = Fraction(str(order["nav"]))
    except (KeyError, TypeError, ValueError, ZeroDivisionError, OverflowError):
        raise ValueError("PURCHASE_NAV_INVALID") from None
    if value <= 0:
        raise ValueError("PURCHASE_NAV_INVALID")
    return value


def _validate_size(nav, weights, entries, size):
    quantities = size.get("quantities") if isinstance(size, dict) else None
    if not isinstance(quantities, dict) or quantities.keys() != weights.keys():
        raise ValueError("PURCHASE_QUANTITY_KEYS")
    whole = unpriced = ZERO
    for key, weight in weights.items():
        price = entries[key]["price"]
        given = quantities[key]
        if given is not None and (type(given) is not int or given < 0):
            raise ValueError("PURCHASE_QUANTITY_TYPE")
        if not weight:
            quantity = 0
        elif price is None:
            quantity = None
            unpriced += weight
        else:
            quantity = nav * weight // price
            whole += quantity * price / nav
        if given != quantity:
            raise ValueError("PURCHASE_QUANTITY_MISMATCH")
    allocated = sum(weights.values(), ZERO)
    expected = {
        "cash": 1 - allocated, "unpriced": unpriced, "rounding": allocated - whole - unpriced,
        "whole": whole, "buy_fee": FEE * whole, "reserve": 1 - whole * (1 + FEE) - unpriced,
    }
    if any(size.get(part) != amount for part, amount in expected.items()):
        raise ValueError("PURCHASE_BALANCE_MISMATCH")
    return quantities, expected


def _missing_day(frame, following, start, end, common, reason, sessions, index):
    if reason == "OLD_FRAME_GAP":
        observed = set(frame.get("span", ()))
        return next((day for day in sessions[index[start]:index[end] + 1] if day not in observed), None)
    if reason == "FOLLOWING_FRAME_GAP" and common not in following.get("span", ()):
        return common
    return None


def _carried_quantity(unit, quantity, new_rows):
    if unit.transfer == "UNCHANGED":
        return quantity
    if unit.transfer != "ADJUSTED":
        return None
    mark, = (row for row in new_rows if row["kind"] == "path")
    # При подтвержденном переносе старая оценка равна новому количеству по новой отметке
    restored = unit.old_value / Fraction(str(mark["price"]))
    if restored.denominator != 1:
        raise ValueError("PURCHASE_ADJUSTED_QUANTITY")
    return int(restored)


def _transfer(start, end, session, frame, following, signal, active):
    from r130.results.sol_2.study import holding_input
    from r131.results.sol_4.hold import assess_holding

    sessions, index = _calendar()
    common = sessions[index[end] + 1] if end != END else None
    if not active:
        return common, {}

    # Принимаем календарные последовательности, не меняя переданный кадр
    left = frame | {"span": list(frame["span"])}
    right = None if following is None else following | {"span": list(following["span"])}
    paths, status = holding_input(start, end, left, right, (sessions, index))
    fallback_day = _missing_day(left, right, start, end, common, status, sessions, index) if paths is None else None
    rows = {}
    for key, quantity in active.items():
        if paths is None:
            rows[key] = {
                "status": "UNKNOWN", "reason": status, "first_reason": status,
                "first_unsupported_session": fallback_day, "checked_through": session,
                "old_value_usd": None, "carried_quantity": None,
            }
            continue
        days, older, newer, actions = paths
        sid = signal["members"][key]["cusip"]
        new_rows = newer.get(sid, [])
        unit = assess_holding(start, end, sid, quantity, days, older.get(sid, []), new_rows, actions, status)
        first_day = unit.first_day
        first_reason = unit.first_reason
        if status == "NO_FOLLOWING" and first_day in (None, common):
            first_day, first_reason = common, status
        if unit.transfer in ("UNKNOWN", "CENSORED") and first_reason is None:
            first_reason = unit.reason
        rows[key] = {
            "status": unit.transfer, "reason": unit.reason,
            "first_reason": first_reason,
            "first_unsupported_session": first_day,
            "checked_through": common if status == "OK" else end,
            "old_value_usd": _text(unit.old_value),
            "carried_quantity": _carried_quantity(unit, quantity, new_rows),
        }
    return common, rows


def purchase(job, order, signal, size, frame, following):
    """Фиксированная цель, условная покупка и отдельная проверка старого лота"""
    from r130.results.sol_2.api import prepare_prices
    from r131.results.sol_4.api import target_weights

    if not isinstance(order, dict) or "x" not in order:
        raise ValueError("PURCHASE_ORDER_INVALID")
    weights = target_weights(job, signal, order["x"])
    nav = _nav(order)
    start, end = job["day"], job["end"]
    if not isinstance(frame, dict) or (frame.get("start"), frame.get("day")) != (start, end):
        raise ValueError("PURCHASE_FRAME_DATES")
    if following is not None and (
        end == END or not isinstance(following, dict)
        or not isinstance(following.get("span"), (list, tuple))
    ):
        raise ValueError("PURCHASE_FOLLOWING_INVALID")
    _, entries = prepare_prices(signal, weights, frame)
    quantities, parts = _validate_size(nav, weights, entries, size)
    first = frame["span"][1]
    active = {key: q for key, q in quantities.items() if q is not None and q > 0}
    common, transfers = _transfer(start, end, first, frame, following, signal, active)

    positions = {}
    for key, weight in weights.items():
        if weight == 0:
            continue
        entry, q = entries[key], quantities[key]
        price = entry["price"]
        reason = "OK" if q else "BELOW_ONE_SHARE" if q == 0 else entry["reason"]
        transfer = transfers.get(key, {
            "status": "NOT_APPLICABLE", "reason": "NO_KNOWN_POSITIVE_QUANTITY",
            "first_reason": None, "first_unsupported_session": None, "checked_through": first,
            "old_value_usd": None, "carried_quantity": None,
        })
        positions[key] = {
            "target_weight": _text(weight), "budget_usd": _text(nav * weight),
            "entry_price_usd": _text(price), "quantity": q, "quantity_reason": reason,
            "quantity_known_from_session": first if q is not None else None,
            "entry_checked_session": first, "nominal_usd": _text(q * price) if q is not None else None,
            "transfer": transfer,
        }

    counts = Counter(unit["status"] for unit in transfers.values())
    public = {
        "targets": len(positions), "positive": len(active),
        "missing": sum(row["quantity"] is None for row in positions.values()),
        "zero": sum(row["quantity"] == 0 for row in positions.values()),
        "transferred": counts["UNCHANGED"] + counts["ADJUSTED"],
        "censored": counts["CENSORED"], "transfer_unknown": counts["UNKNOWN"],
    }
    private = {
        "day": start, "end": end, "entry_session": first, "common_session": common,
        "nav_usd": _text(nav), "money_usd": {key: _text(parts[key] * nav) for key in MONEY_FIELDS},
        "positions": positions, "execution": "UNKNOWN", "quote_available_at": None,
        "entry_stage": "CONDITIONAL_FIRST_SESSION_MARK",
        "reserve_status": "OK" if parts["reserve"] >= 0 else "STOP",
        "reserve_reason": None if parts["reserve"] >= 0 else "PURCHASE_RESERVE_SHORTAGE",
    }
    return {"public": public, "private": private}
