"""Точная проверка лимитов сохраненных заявок при сдвиге цены закрытия"""

from fractions import Fraction


BP_PER_UNIT = 10_000
MICRO_USD_PER_CENT = 10_000
REPORT_THRESHOLDS_BP = (0, 1, 5, 10, 25, 50, 100)
MAX_SHIFT_BP = REPORT_THRESHOLDS_BP[-1]
SIDES = ("BUY", "SELL")


def exact(value):
    """Целое число или точная строка вида числитель/знаменатель"""
    if value.denominator == 1:
        return value.numerator
    return str(value)


def order_limits(orders):
    """Сводка и строки CSV для сохраненных проверок цен

    Общий неблагоприятный сдвиг увеличивает цену покупки и уменьшает
    цену продажи, отметка для оценки позиций остается исходной
    """
    rows = []
    filled = []
    for order in orders:
        is_buy = order["sent"] > 0
        side = "BUY" if is_buy else "SELL"
        close = order["close_cents"]
        margin = order["limit_cents"] - close
        margin_cents = margin if is_buy else -margin
        fraction = Fraction(margin_cents, close)
        headroom_bp = fraction * BP_PER_UNIT
        accepted = order["filled"] != 0

        first_whole_refusal = None
        status_at_cap = "ORIGINAL_REFUSAL"
        if accepted:
            first_whole_refusal = headroom_bp.numerator // headroom_bp.denominator + 1
            status_at_cap = "LIMIT_FAIL" if headroom_bp < MAX_SHIFT_BP else "ELIGIBLE"

        row = {
            **order,
            "side": side,
            "base_status": "FILLED" if accepted else "REFUSED",
            "headroom_cents": margin_cents,
            "headroom_fraction": exact(fraction),
            "headroom_bp": exact(headroom_bp),
            "executed_nominal_micro": abs(order["filled"]) * close * MICRO_USD_PER_CENT,
            "first_whole_refusal_bp": first_whole_refusal,
            "status_at_100bp": status_at_cap,
        }
        rows.append(row)
        if accepted:
            filled.append((headroom_bp, row))

    thresholds = []
    by_side = {}
    for side in SIDES:
        side_fills = [(bp, row) for bp, row in filled if row["side"] == side]
        denominator = sum(row["executed_nominal_micro"] for _, row in side_fills)
        base_refused = sum(row["side"] == side and row["base_status"] == "REFUSED"
                           for row in rows)
        for threshold in REPORT_THRESHOLDS_BP:
            near = [row for bp, row in side_fills if bp <= threshold]
            near_nominal = sum(row["executed_nominal_micro"] for row in near)
            nominal_share = exact(Fraction(near_nominal, denominator)) if denominator else None
            thresholds.append({
                "side": side,
                "threshold_bp": threshold,
                "executed_orders": len(side_fills),
                "executed_nominal_micro": denominator,
                "at_or_below_threshold_orders": len(near),
                "at_or_below_threshold_nominal_micro": near_nominal,
                "at_or_below_threshold_nominal_share": nominal_share,
                "new_refusals_at_threshold": sum(bp < threshold for bp, _ in side_fills),
            })
        last = thresholds[-1]
        by_side[side] = {
            "filled": len(side_fills),
            "refused": base_refused,
            "executed_nominal_micro": denominator,
            "headroom_le_100bp_orders": last["at_or_below_threshold_orders"],
            "headroom_le_100bp_nominal_micro": last["at_or_below_threshold_nominal_micro"],
            "headroom_le_100bp_nominal_share": last["at_or_below_threshold_nominal_share"],
            "new_refusals_at_100bp": last["new_refusals_at_threshold"],
        }

    filled.sort(key=lambda pair: (
        pair[0], pair[1]["execution"], pair[1]["security_id"], pair[1]["side"], pair[1]["model"]
    ))
    events = [
        {
            "boundary_bp": exact(bp),
            "execution": row["execution"],
            "security_id": row["security_id"],
            "side": row["side"],
            "model": row["model"],
            "signal": row["signal"],
            "close_cents": row["close_cents"],
            "limit_cents": row["limit_cents"],
            "status_at_boundary": "ELIGIBLE",
            "status_strictly_above_boundary": "LIMIT_FAIL",
            "crossing_within_0_100bp": bp < MAX_SHIFT_BP,
            "first_whole_refusal_bp": row["first_whole_refusal_bp"],
        }
        for bp, row in filled if bp <= MAX_SHIFT_BP
    ]
    first = filled[0] if filled else None
    summary = {
        "total_rows": len(rows),
        "filled": len(filled),
        "refused": len(rows) - len(filled),
        "first_boundary_bp": exact(first[0]) if first else None,
        "first_whole_refusal_bp": first[1]["first_whole_refusal_bp"] if first else None,
        "changes_below_100bp": len({bp for bp, _ in filled if bp < MAX_SHIFT_BP}),
        "changed_orders_at_100bp": sum(bp < MAX_SHIFT_BP for bp, _ in filled),
        "by_side": by_side,
    }
    return {
        "summary": summary,
        "rows": {
            "orders.csv": rows,
            "order_limit_thresholds.csv": thresholds,
            "order_limit_events.csv": events,
        },
    }
