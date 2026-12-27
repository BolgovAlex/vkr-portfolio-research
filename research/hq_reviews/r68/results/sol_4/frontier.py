"""Точные радиусы потери преимущества на сохраненных количествах"""

from collections import defaultdict
from fractions import Fraction
from math import floor


PAIRS = (("B", "M"), ("B", "H"), ("H", "M"))
MAX_BP = 100


def _segments(caps, reductions):
    # Производная суммы min(r, cap) меняется только на насыщении полезного ключа
    drops = defaultdict(Fraction)
    active = Fraction(0)
    for key, reduction in reductions.items():
        cap = min(caps[key], MAX_BP)
        if cap > 0 and reduction > 0:
            active += reduction
            drops[cap] += reduction
    drops[MAX_BP] += 0

    segments = []
    left = value = Fraction(0)
    for right, drop in sorted(drops.items()):
        end = value + active * (right - left)
        segments.append((left, right, value, end, active))
        left, value = right, end
        active -= drop
    return segments


def _first_touch(segments, target):
    for left, _, low, high, slope in segments:
        if low == target:
            return left
        if low < target <= high:
            return left + (target - low) / slope
    return None


def _witness(
    pair, initial_gap, direction, groups, caps, reductions, name, radius, *, maximize_advantage,
):
    left, right = pair.split("-")
    stamp = {"pair": pair, "witness": name, "radius_bp": radius}
    monthly = defaultdict(lambda: [Fraction(0), Fraction(0), 0])
    key_rows = []
    selection_sign = -1 if maximize_advantage else 1
    for key, group in sorted(groups.items()):
        shift = min(radius, caps[key])
        if not shift or selection_sign * reductions[key] <= 0:
            continue
        side_sign = 1 if group["side"] == "buy" else -1
        close = group["close_cents"]
        stressed_price = close + Fraction(side_sign * close, 10_000) * shift
        limits = [order["limit_cents"] for order in group["orders"]]
        binding_price = min(limits) if side_sign == 1 else max(limits)
        if side_sign * (binding_price - stressed_price) < 0:
            raise ValueError(f"Свидетельство пересекает лимит заявки для {pair}, {key}")
        price_slopes = group["price_micro_per_bp"]
        fee_slopes = group["fee_micro_per_bp"]
        price_delta = shift * (price_slopes.get(left, 0) - price_slopes.get(right, 0))
        fee_delta = shift * (fee_slopes.get(left, 0) - fee_slopes.get(right, 0))
        reduction = shift * reductions[key]
        if direction * (price_delta + fee_delta) != reduction:
            raise ValueError(f"Расхождение компонент цены и комиссии для {pair}, {key}")
        month = group["date"][:7]
        totals = monthly[month]
        totals[0] += price_delta
        totals[1] += fee_delta
        totals[2] += 1
        key_rows.append({
            **stamp,
            "key": key,
            "date": group["date"],
            "side": group["side"],
            "original_close_cents": close,
            "stress_price_cents": stressed_price,
            "binding_price_cents": binding_price,
            "used_executions": len(limits),
            "key_limit_bp": group["cap_bp"],
            "witness_key_cap_bp": caps[key],
            "adverse_shift_bp": shift,
            "remaining_to_key_limit_bp": group["cap_bp"] - shift,
            "price_difference_micro": price_delta,
            "fee_difference_micro": fee_delta,
            "reduction_of_initial_advantage_micro": reduction,
        })

    month_rows = []
    for month in sorted({group["date"][:7] for group in groups.values()}):
        price_delta, fee_delta, count = monthly[month]
        month_rows.append({
            **stamp,
            "month": month,
            "shifted_keys": count,
            "price_difference_micro": price_delta,
            "fee_difference_micro": fee_delta,
            "reduction_of_initial_advantage_micro": direction * (price_delta + fee_delta),
        })
    price_delta = sum(row["price_difference_micro"] for row in month_rows)
    fee_delta = sum(row["fee_difference_micro"] for row in month_rows)
    witness = {
        **stamp,
        "shifted_keys": len(key_rows),
        "price_difference_micro": price_delta,
        "fee_difference_micro": fee_delta,
        "reduction_of_initial_advantage_micro": direction * (price_delta + fee_delta),
        "signed_gap_after_micro": initial_gap - price_delta - fee_delta,
    }
    return witness, key_rows, month_rows


def frontiers(groups, end_nav):
    """Вернуть точные пороги и достигающие их общие сдвиги по ключам

    В свидетельствах все отсутствующие ключи имеют нулевой сдвиг
    При целом радиусе сам сдвиг ключа может быть дробным
    Целые сдвиги по всем ключам имеют отдельную колонку и свидетельство
    Направленные границы при радиусе 100 относятся к лидеру в исходных данных
    При исходном равенстве сохраняется TOUCH без направленных границ
    """
    caps = {key: Fraction(group["cap_bp"]) for key, group in groups.items()}
    whole_caps = {key: Fraction(floor(cap)) for key, cap in caps.items()}
    uniform_limit = min(caps.values(), default=None)
    uniform_keys = "|".join(sorted(key for key, cap in caps.items() if cap == uniform_limit))
    rows = {name: [] for name in (
        "frontiers.csv", "frontier_segments.csv", "frontier_witnesses.csv",
        "frontier_keys.csv", "frontier_months.csv",
    )}
    summary = {}
    for left, right in PAIRS:
        pair = f"{left}-{right}"
        initial_gap = end_nav[left] - end_nav[right]
        target = abs(initial_gap)
        direction = int(initial_gap > 0) - int(initial_gap < 0)
        reductions = {
            key: direction * (group["slopes_micro"].get(left, 0)
                              - group["slopes_micro"].get(right, 0))
            for key, group in groups.items()
        }
        segments = _segments(caps, reductions)
        if direction:
            for r0, r1, f0, f1, slope in segments:
                rows["frontier_segments.csv"].append({
                    "pair": pair,
                    "radius_lo_bp": r0,
                    "radius_hi_bp": r1,
                    "max_reduction_at_lo_micro": f0,
                    "max_reduction_at_hi_micro": f1,
                    "slope_micro_per_bp": slope,
                })
        touch = _first_touch(segments, target)
        max_reduction = segments[-1][3]
        max_increase = sum(-min(reductions[key], 0) * min(MAX_BP, cap) for key, cap in caps.items())
        strict_infimum = first_whole = first_whole_key = None
        status = "NO"
        if touch is not None:
            status = "TOUCH"
            if max_reduction > target:
                status = "CROSS"
                strict_infimum = touch
                first_whole = floor(touch) + 1
                whole_segments = _segments(whole_caps, reductions)
                whole_touch = _first_touch(whole_segments, target)
                if whole_touch is not None and whole_segments[-1][3] > target:
                    first_whole_key = floor(whole_touch) + 1

        row = {
            "pair": pair,
            "initial_gap_micro": initial_gap,
            "leading_model": left if direction > 0 else right if direction < 0 else "TIE",
            "uniform_limit_bp": uniform_limit,
            "uniform_binding_keys": uniform_keys,
            "radius_max_bp": MAX_BP,
            "feasibility_scope": "LIMITS_ONLY",
            "frontier_status": status,
            "touch_bp": touch,
            "strict_infimum_bp": strict_infimum,
            "strict_infimum_attained": False if status == "CROSS" else None,
            "first_whole_radius_cross_bp": first_whole,
            "first_whole_key_cross_bp": first_whole_key,
            "minimum_remaining_advantage_100_micro": target - max_reduction if direction else None,
            "max_reduction_100_micro": max_reduction if direction else None,
            "gap_at_max_reduction_100_micro": initial_gap - direction * max_reduction if direction else None,
            "gap_at_max_advantage_100_micro": initial_gap + direction * max_increase if direction else None,
            "cash_feasibility_status": "UNKNOWN",
            "after_package_change_status": "UNKNOWN",
        }
        summary[pair] = row
        rows["frontiers.csv"].append(row)
        requests = (
            ("TOUCH", touch, caps, False),
            ("FIRST_WHOLE_RADIUS_CROSS", first_whole, caps, False),
            ("FIRST_WHOLE_KEYS_CROSS", first_whole_key, whole_caps, False),
            ("MAX_REDUCTION_100", MAX_BP if direction else None, caps, False),
            ("MAX_ADVANTAGE_100", MAX_BP if direction else None, caps, True),
        )
        for name, radius, witness_caps, maximize_advantage in requests:
            if radius is None:
                continue
            witness, keys, months = _witness(
                pair, initial_gap, direction, groups, witness_caps, reductions, name, radius,
                maximize_advantage=maximize_advantage,
            )
            rows["frontier_witnesses.csv"].append(witness)
            rows["frontier_keys.csv"].extend(keys)
            rows["frontier_months.csv"].extend(months)
    return {"summary": summary, "rows": rows}
