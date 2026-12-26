"""Условное исполнение одной заявки в закрепленном снимке стакана"""

from fractions import Fraction


MAX_LEVEL = 4
FEE_RATE = Fraction(3, 10_000)


def _integer(value, name, minimum):
    if type(value) is not int or value < minimum:
        raise ValueError(f"{name} must be an integer >= {minimum}")
    return value


def _direction(change):
    if type(change) is not int or change == 0:
        raise ValueError("change must be a nonzero signed integer")
    return 1 if change > 0 else -1


def _unmeasured(mark_cents):
    return {
        "signed_qty": None,
        "mark_cents": mark_cents,
        "midpoint_cents": None,
        "best_cents": None,
        "last_price_cents": None,
        "vwap_cents": None,
        "slippage_bps": None,
        "depth_bps": None,
        "gross_usd": None,
        "move_usd": None,
        "spread_usd": None,
        "depth_usd": None,
        "fee_usd": None,
        "arrival_base_usd": None,
    }


def measure(change, mark_cents, midpoint_cents, best_cents, parts):
    """Разложить стоимость доказанных исполнений в порядке прохода"""
    direction = _direction(change)
    _integer(mark_cents, "mark_cents", 1)
    _integer(best_cents, "best_cents", 1)
    if type(midpoint_cents) not in (int, Fraction) or midpoint_cents <= 0:
        raise ValueError("midpoint_cents must be a positive exact price")
    midpoint = Fraction(midpoint_cents)

    filled = 0
    notional_cents = 0
    last_price = None
    for price, quantity in parts:
        _integer(price, "slice price", 1)
        _integer(quantity, "slice quantity", 0)
        filled += quantity
        notional_cents += price * quantity
        if quantity:
            last_price = price
    if filled > abs(change):
        raise ValueError("filled quantity exceeds the order quantity")

    gross = Fraction(notional_cents, 100)
    vwap = Fraction(notional_cents, filled) if filled else None
    slippage_bps = depth_bps = None
    if vwap is not None:
        slippage_bps = 10_000 * direction * (vwap - midpoint) / midpoint
        depth_bps = 10_000 * direction * (vwap - best_cents) / midpoint

    return {
        "signed_qty": direction * filled,
        "mark_cents": mark_cents,
        "midpoint_cents": midpoint,
        "best_cents": best_cents,
        "last_price_cents": last_price,
        "vwap_cents": vwap,
        "slippage_bps": slippage_bps,
        "depth_bps": depth_bps,
        "gross_usd": gross,
        "move_usd": direction * filled * (midpoint - mark_cents) / 100,
        "spread_usd": direction * filled * (best_cents - midpoint) / 100,
        "depth_usd": Fraction(direction * (notional_cents - filled * best_cents), 100),
        "fee_usd": gross * FEE_RATE,
        "arrival_base_usd": filled * midpoint / 100,
    }


def _snapshot(levels, arrival_ms):
    exact = {}
    for row in levels:
        if row["arrival_ms"] != arrival_ms:
            continue
        _integer(row["arrival_ms"], "snapshot arrival_ms", 0)
        level = _integer(row["level"], "level", 1)
        if level > MAX_LEVEL or level in exact:
            raise ValueError(f"invalid or duplicate level {level}")
        bid = _integer(row["bid_cents"], "bid_cents", 1)
        ask = _integer(row["ask_cents"], "ask_cents", 1)
        bid_qty = _integer(row["bid_qty"], "bid_qty", 0)
        ask_qty = _integer(row["ask_qty"], "ask_qty", 0)
        if bid > ask:
            raise ValueError(f"crossed snapshot at level {level}")
        exact[level] = (bid, bid_qty, ask, ask_qty)

    ordered = sorted(exact.items())
    for (_, inside), (_, outside) in zip(ordered, ordered[1:]):
        if inside[0] <= outside[0] or inside[2] >= outside[2]:
            raise ValueError("nonmonotone snapshot prices")
    return ordered


def walk(change, limit_cents, mark_cents, arrival_ms, levels):
    """Пройти доступный префикс своего снимка и сохранить неизвестный остаток"""
    direction = _direction(change)
    _integer(limit_cents, "limit_cents", 1)
    _integer(mark_cents, "mark_cents", 1)
    _integer(arrival_ms, "arrival_ms", 0)
    snapshot = _snapshot(levels, arrival_ms)
    side_price = 2 if direction > 0 else 0
    side_quantity = side_price + 1

    if not snapshot or snapshot[0][0] != 1:
        return {
            "status": "UNKNOWN",
            "reason": "MISSING_LEVEL" if snapshot else "NO_SNAPSHOT_AT_ARRIVAL",
            "remaining_qty": None,
            "top_qty": None,
            **_unmeasured(mark_cents),
            "slices": [
                {"level": level, "price_cents": row[side_price], "signed_qty": None}
                for level, row in snapshot
            ],
        }

    top = snapshot[0][1]
    midpoint = Fraction(top[0] + top[2], 2)
    remaining = abs(change)
    previous_level = 0
    gap = False
    resolved = False
    parts = []
    slices = []
    for level, row in snapshot:
        price = row[side_price]
        gap = gap or level != previous_level + 1
        previous_level = level
        if resolved:
            executed = 0
        elif gap:
            executed = None
        elif direction * (price - limit_cents) > 0:
            executed = 0
            resolved = True
        else:
            executed = min(remaining, row[side_quantity])
            remaining -= executed
            resolved = remaining == 0
            parts.append((price, executed))
        signed = None if executed is None else direction * executed
        slices.append({"level": level, "price_cents": price, "signed_qty": signed})

    reason = ""
    if not resolved:
        reason = "MISSING_LEVEL" if gap or previous_level < MAX_LEVEL else "VISIBLE_DEPTH_EXHAUSTED"
    return {
        "status": "OK" if resolved else "UNKNOWN",
        "reason": reason,
        "remaining_qty": remaining if resolved else None,
        "top_qty": top[side_quantity],
        **measure(change, mark_cents, midpoint, top[side_price], parts),
        "slices": slices,
    }
