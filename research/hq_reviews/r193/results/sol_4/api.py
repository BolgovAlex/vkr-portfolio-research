"""Совпадение пакетов и исполненного номинала на общем календаре M03 R2"""

from collections import Counter
from datetime import date
from decimal import Decimal, ROUND_HALF_EVEN, localcontext

from r193 import feed


ZERO = Decimal(0)
CUTOFF = Decimal("0.95")
SIGNALS = 25
SIDES = ("buy", "sell")
RESIDUAL = ("different_quantity", "opposite_direction", "other_order_unfilled", "one_sided_order", "order_unknown")
KEY_MATCHES = ("left_only", "right_only", "opposite_direction", "different_quantity",
               "same_quantity_different_price", "identical")
TOTALS = ("notional_left_usd", "notional_right_usd", "common_usd")


def _jsonable(value):
    if isinstance(value, Decimal):
        return format(value, "f") if value.as_tuple().exponent <= -12 else f"{value:.12f}"
    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_jsonable(item) for item in value]
    return value


def _sum(values, initial=0):
    values = list(values)
    return None if any(value is None for value in values) else sum(values, initial)


def _ratio(left, right, common):
    if None in (left, right, common) or not left + right:
        return None
    return 2 * common / (left + right)


def _packet(mapping, has_fee):
    if mapping is None:
        return
    if not isinstance(mapping, dict):
        raise ValueError("STOP")
    for key, entry in mapping.items():
        if (
            not isinstance(key, str)
            or not key
            or len(entry) != 2 + has_fee
            or type(entry[0]) is not int
            or entry[0] == 0
            or any(not isinstance(value, Decimal) or not value.is_finite() for value in entry[1:])
            or entry[1] <= 0
            or (has_fee and entry[2] < 0)
        ):
            raise ValueError("STOP")


def _book_packet(signal):
    orders, fills = signal.get("orders"), signal.get("fills")
    _packet(orders, False)
    _packet(fills, True)
    if orders is not None and fills is not None:
        for key, (quantity, _, _) in fills.items():
            ordered = orders[key][0]
            if quantity * ordered <= 0 or abs(quantity) > abs(ordered):
                raise ValueError("STOP")
    return orders, fills


def _side(quantity):
    return "buy" if quantity > 0 else "sell"


def _nominals(fills):
    if fills is None:
        return None
    sums = dict.fromkeys(SIDES, ZERO)
    for quantity, price, _ in fills.values():
        sums[_side(quantity)] += abs(quantity) * price
    return sums


def _order_keys(left, right):
    if left is None or right is None:
        return None
    counts = Counter()
    for key in left.keys() | right.keys():
        if key not in right:
            counts["left_only"] += 1
        elif key not in left:
            counts["right_only"] += 1
        else:
            q, price = left[key]
            other_q, other_price = right[key]
            if q * other_q < 0:
                counts["opposite_direction"] += 1
            elif q != other_q:
                counts["different_quantity"] += 1
            elif price != other_price:
                counts["same_quantity_different_price"] += 1
            else:
                counts["identical"] += 1
    return {name: counts[name] for name in KEY_MATCHES}


def _fills(left, right, left_orders, right_orders):
    if left is None or right is None:
        return None, None, None, None
    common = dict.fromkeys(SIDES, ZERO)
    residual = dict.fromkeys(RESIDUAL, ZERO)
    counts = Counter()
    largest = None
    for key in sorted(left.keys() | right.keys()):
        l, r = left.get(key), right.get(key)
        if l is not None and r is not None:
            q, price, _ = l
            other_q, other_price, _ = r
            if price != other_price:
                raise ValueError("STOP")
            if q * other_q < 0:
                kind = "opposite_direction"
                diff = (abs(q) + abs(other_q)) * price
            else:
                common[_side(q)] += min(abs(q), abs(other_q)) * price
                diff = abs(q - other_q) * price
                kind = "different_quantity" if diff else "identical_quantity_and_price"
        else:
            entry, other_orders = (l, right_orders) if l is not None else (r, left_orders)
            quantity, price, _ = entry
            diff = abs(quantity) * price
            if other_orders is None:
                kind = "order_unknown"
            else:
                kind = "other_order_unfilled" if key in other_orders else "one_sided_order"
        counts[kind] += 1
        if diff:
            residual[kind] += diff
            if largest is None or diff > largest["unmatched_usd"]:
                largest = {"id": key, "kind": kind, "unmatched_usd": diff,
                           "left_filled_shares": l[0] if l is not None else 0,
                           "right_filled_shares": r[0] if r is not None else 0,
                           "model_price_usd": price}
    return common, residual, {k: counts[k] for k in (*RESIDUAL, "identical_quantity_and_price")}, largest


def _refusals(orders, fills, execution):
    if orders is None or fills is None:
        return None
    return [
        {"id": key, "execution": execution, "side": _side(quantity), "limit_usd": abs(quantity) * price}
        for key, (quantity, price) in sorted(orders.items()) if key not in fills
    ]


def _day(left, right):
    execution = left["execution"]
    orders_l, fills_l = _book_packet(left)
    orders_r, fills_r = _book_packet(right)
    amounts_l, amounts_r = _nominals(fills_l), _nominals(fills_r)
    common, residual, fill_keys, largest = _fills(fills_l, fills_r, orders_l, orders_r)
    return {
        "signal": left["signal"],
        "execution": execution,
        "same_orders": orders_l == orders_r if None not in (orders_l, orders_r) else None,
        "same_fills": fills_l == fills_r if None not in (fills_l, fills_r) else None,
        "notional_left_usd": sum(amounts_l.values(), ZERO) if amounts_l is not None else None,
        "notional_right_usd": sum(amounts_r.values(), ZERO) if amounts_r is not None else None,
        "common_usd": sum(common.values(), ZERO) if common is not None else None,
        "left_by_side": amounts_l,
        "right_by_side": amounts_r,
        "common_by_side": common,
        "unmatched_by_reason_usd": residual,
        "order_keys": _order_keys(orders_l, orders_r),
        "fill_keys": fill_keys,
        "refusals_left": _refusals(orders_l, fills_l, execution),
        "refusals_right": _refusals(orders_r, fills_r, execution),
        "largest_unmatched_issue": largest,
    }


def _collect(rows, field, initial=0):
    maps = [row[field] for row in rows]
    if any(d is None for d in maps):
        return None
    return {key: sum((d[key] for d in maps), initial) for key in maps[0]}


def _refusal_summary(rows, field):
    batches = [row[field] for row in rows]
    if any(batch is None for batch in batches):
        return None
    entries = [item for batch in batches for item in batch]
    issues = {}
    sides = Counter()
    for row in entries:
        day = row["execution"]
        data = issues.setdefault(row["id"], {"count": 0, "limit_usd": ZERO, "first": day, "last": day})
        data["count"] += 1
        data["limit_usd"] += row["limit_usd"]
        data["last"] = day
        sides[row["side"]] += 1
    return {
        "count": len(entries),
        "buy_count": sides["buy"],
        "sell_count": sides["sell"],
        "limit_usd": sum((r["limit_usd"] for r in issues.values()), ZERO),
        "by_issue": issues,
    }


def _public_day(row):
    return {key: row[key] for key in ("signal", "execution", "same_orders", "same_fills", *TOTALS)}


def _peak(rows, discrepancy):
    if any(row[key] is None for row in rows for key in TOTALS):
        return None
    row = max(rows, key=discrepancy)
    left, right, common = (row[key] for key in TOTALS)
    return {
        **_public_day(row),
        "signed_difference_usd": left - right,
        "unmatched_usd": left + right - 2 * common,
        "largest_unmatched_issue": row["largest_unmatched_issue"],
    }


def _overlap(left, right):
    l, r = left.get("signals"), right.get("signals")
    bare = {"status": "UNKNOWN", "same_orders": None, "same_fills": None, "rows": [],
            "overlap_ratio": None, "threshold_pass": None, **dict.fromkeys(TOTALS)}
    if l is None or r is None:
        return bare
    if len(l) != SIGNALS or len(r) != SIGNALS:
        raise ValueError("STOP")
    if any(s.get(key) is None for book in (l, r) for s in book for key in ("signal", "execution")):
        return bare
    prior = ""
    for a, b in zip(l, r, strict=True):
        signal, execution = a["signal"], a["execution"]
        if (
            (signal, execution) != (b["signal"], b["execution"])
            or date.fromisoformat(signal).isoformat() != signal
            or date.fromisoformat(execution).isoformat() != execution
            or not prior <= signal < execution
        ):
            raise ValueError("STOP")
        prior = execution

    rows = [_day(a, b) for a, b in zip(l, r, strict=True)]
    totals = {key: _sum((row[key] for row in rows), ZERO) for key in TOTALS}
    turnover_l, turnover_r, common = totals.values()
    ratio = _ratio(turnover_l, turnover_r, common)
    same_orders = _sum(row["same_orders"] for row in rows)
    same_fills = _sum(row["same_fills"] for row in rows)
    changes = Counter((row["same_orders"], row["same_fills"]) for row in rows)
    transitions = {
        "same_to_same": changes[True, True],
        "same_to_different": changes[True, False],
        "different_to_same": changes[False, True],
        "different_to_different": changes[False, False],
        "unknown": sum(count for key, count in changes.items() if None in key),
    }
    by_side = [_collect(rows, f, ZERO) for f in ("left_by_side", "right_by_side", "common_by_side")]
    split = _collect(rows, "unmatched_by_reason_usd", ZERO)
    if split is not None and sum(split.values(), ZERO) != turnover_l + turnover_r - 2 * common:
        raise ValueError("STOP")

    return {
        "status": "PASS" if None not in (ratio, same_orders, same_fills) else "UNKNOWN",
        "same_orders": same_orders,
        "same_fills": same_fills,
        **totals,
        "overlap_ratio": ratio,
        "threshold_pass": None if ratio is None else 2 * common >= CUTOFF * (turnover_l + turnover_r),
        "rows": [_public_day(row) for row in rows],
        "package_transitions": transitions,
        "order_key_counts": _collect(rows, "order_keys"),
        "fill_key_counts": _collect(rows, "fill_keys"),
        "notional_by_side": {
            side: {key: None if val is None else val[side] for key, val in zip(TOTALS, by_side, strict=True)}
            for side in SIDES
        },
        "initial_execution": {
            **_public_day(rows[0]), "common_by_side": rows[0]["common_by_side"],
            "overlap_ratio": _ratio(*(rows[0][key] for key in TOTALS)),
        },
        "refusals_left": _refusal_summary(rows, "refusals_left"),
        "refusals_right": _refusal_summary(rows, "refusals_right"),
        "unmatched_by_reason_usd": split,
        "largest_total_difference": _peak(rows, lambda row: abs(row["notional_left_usd"] - row["notional_right_usd"])),
        "largest_unmatched_day": _peak(
            rows, lambda row: row["notional_left_usd"] + row["notional_right_usd"] - 2 * row["common_usd"]
        ),
    }


def overlap(left, right):
    """Сравнить пакеты H и контроля на тех же 25 сигналах и датах исполнения"""
    with localcontext() as ctx:
        ctx.prec, ctx.rounding = 60, ROUND_HALF_EVEN
        try:
            return _jsonable(_overlap(left, right))
        except (AttributeError, KeyError, TypeError, ValueError):
            raise ValueError("STOP") from None


def study():
    """Взять опубликованные книги и проверить общий календарь через feed"""
    books = feed.books()
    if set(books) != set(feed.BOOKS):
        raise ValueError("STOP")
    base = books["H"]
    dates = list(base["nav"])
    intervals = feed.intervals(base)
    if len(dates) != 503 or len(intervals) != 24 or (
        intervals[0][0], intervals[-1][1]
    ) != ("2017-04-03", "2019-04-01"):
        raise ValueError("STOP")
    result = {}
    for key in feed.CONTROLS:
        if list(books[key]["nav"]) != dates or feed.intervals(books[key]) != intervals:
            raise ValueError("STOP")
        result[key] = overlap(base, books[key])
    return {"status": "PASS" if all(r["status"] == "PASS" for r in result.values()) else "UNKNOWN", **result}
