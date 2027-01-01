"""Границы разности с удержанием при сокращении исполненных покупок"""

from fractions import Fraction

from r198 import feed


def _basis_points(slippage, notional):
    return feed.ratio(Fraction(10_000 * slippage, notional))


def _kept(quantities):
    return {name: qty for name, qty in quantities.items() if qty}


def _endpoint(sales_net, quantities, units, direction):
    kept = {name: qty for name, qty in quantities.items() if direction * units[name] >= 0}
    return {"net": sales_net + sum(units[name] * qty for name, qty in kept.items()), "kept": kept}


def _no_witness(reason):
    return {"count": None, "kept": None, "net": None, "reason": reason}


def _sign_change(net, quantities, units):
    if net == 0:
        return _no_witness("BASELINE_ZERO"), {"count": 0, "kept": quantities.copy(), "net": 0}

    sign = 1 if net > 0 else -1
    ranked = sorted(
        ((sign * units[name], name) for name in quantities if sign * units[name] > 0),
        key=lambda item: (-item[0], item[1]),
    )
    kept = quantities.copy()
    remaining = abs(net)
    count = 0
    equal = None
    for benefit, name in ranked:
        available = kept[name]
        units_to_zero, remainder = divmod(remaining, benefit)
        if equal is None and remainder == 0 and 0 < units_to_zero <= available:
            equal_kept = kept | {name: available - units_to_zero}
            equal = {"count": count + units_to_zero, "kept": _kept(equal_kept), "net": 0}

        dropped = min(available, units_to_zero + 1)
        remaining -= dropped * benefit
        kept[name] -= dropped
        count += dropped
        if remaining < 0:
            return {"count": count, "kept": _kept(kept), "net": sign * remaining}, equal

    return _no_witness("OPPOSITE_SIGN_UNATTAINABLE"), equal


def envelope(s):
    """Посчитать точные границы для нормализованного закрытого шага TEST"""
    try:
        feed.validate(s)
    except ValueError as exc:
        status, _, reason = str(exc).partition(" ")
        if status == "UNKNOWN":
            return {"status": "UNKNOWN", "reason": reason}
        raise ValueError("STOP") from None
    except (AttributeError, TypeError):
        # Начальный капитал в feed проверяется до всех цен среза
        if isinstance(s, dict):
            marks = s.get("marks")
            if marks is None or (isinstance(marks, dict) and None in marks.values()):
                return {"status": "UNKNOWN", "reason": "нет начальной отметки"}
        raise ValueError("STOP") from None

    sales = s["sales"]
    buys = s["buys"]
    marks = s["marks"]
    close_marks = s["next"]["marks"]
    components = {}
    notional = 0
    for name, row in sorted(feed.trades(s, "DONE").items()):
        qty, price = row["qty"], row["price"]
        nominal = abs(qty) * marks[name] * feed.CENT
        slippage = qty * (price - marks[name]) * feed.CENT
        notional += nominal
        components[name] = {
            "side": "SALE" if qty < 0 else "BUY",
            "slippage": slippage,
            "fee": row["fee"],
            "slippage_bp": _basis_points(slippage, nominal),
            "net": qty * close_marks[name] * feed.CENT + row["net"],
        }

    slippage = sum(row["slippage"] for row in components.values())
    costs = {
        "slippage": slippage,
        "fee": sum(row["fee"] for row in components.values()),
        "slippage_bp": _basis_points(slippage, notional) if notional else None,
    }
    if not notional:
        costs["reason"] = "NO_EXECUTED_NOTIONAL"

    sales_net = sum(components[name]["net"] for name in sales)
    quantities = {name: buys[name]["qty"] for name in sorted(buys)}
    units = {name: components[name]["net"] // qty for name, qty in quantities.items()}
    net = sales_net + sum(components[name]["net"] for name in buys)
    low = _endpoint(sales_net, quantities, units, -1)
    high = _endpoint(sales_net, quantities, units, 1)
    flip, equal = _sign_change(net, quantities, units)
    if equal is None:
        reason = "ZERO_NOT_CERTIFIED" if low["net"] <= 0 <= high["net"] else "ZERO_OUTSIDE_RANGE"
        equal = _no_witness(reason)
        if reason == "ZERO_NOT_CERTIFIED":
            equal["status"] = "UNKNOWN"

    return {
        "status": "PASS",
        "components": components,
        "costs": costs,
        "sales_net": sales_net,
        "net": net,
        "low": low,
        "high": high,
        "flip": flip,
        "equal": equal,
    }


def study():
    """Выполнить один и тот же расчет на девяти закрытиях штаба"""
    cases = {key: envelope(s) for key, s in feed.cases()}
    known = {key: row for key, row in cases.items() if row["status"] == "PASS"}
    return {
        "cases": cases,
        "summary": {
            "known": len(known),
            "unknown": len(cases) - len(known),
            "above_hold": sum(row["net"] > 0 for row in known.values()),
            "equal_to_hold": sum(row["net"] == 0 for row in known.values()),
            "below_hold": sum(row["net"] < 0 for row in known.values()),
            "strict_flip": [key for key, row in known.items() if row["flip"]["count"] is not None],
            "zero_witness": [key for key, row in known.items() if row["equal"]["net"] == 0],
        },
    }
