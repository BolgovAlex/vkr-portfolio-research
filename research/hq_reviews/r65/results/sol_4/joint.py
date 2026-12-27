"""Рациональные сертификаты для одновременных неблагоприятных сдвигов цены"""

from collections import defaultdict
from fractions import Fraction


PAIRS = (("B", "M"), ("B", "H"), ("H", "M"))


def exact(number):
    if not isinstance(number, Fraction):
        return number
    if number.denominator == 1:
        return number.numerator
    return str(number)


def individual_limit(key, group, checks):
    """Каждый строковый бюджет дает необходимый поэлементный предел"""
    known = [Fraction(group["limit_bps"])]
    known.extend(Fraction(check["slack_micro"], rate)
                 for check in checks if (rate := check["rates"].get(key, 0)) > 0)
    return min(known)


def inverse_capped_sum(caps, slopes, intercept, target):
    """Инвертирует кусочно-линейную сумму по ее отрезкам"""
    if target <= intercept:
        return Fraction(0)
    breaks = defaultdict(Fraction)
    for key, slope in slopes.items():
        limit = caps[key]
        if limit > 0 and slope > 0:
            breaks[limit] += slope
    width_start = Fraction(0)
    value = Fraction(intercept)
    remaining = sum(breaks.values(), Fraction(0))
    for width_end, slope_ending in sorted(breaks.items()):
        next_value = value + remaining * (width_end - width_start)
        if target <= next_value:
            return width_start + (target - value) / remaining
        value = next_value
        remaining -= slope_ending
        width_start = width_end
    return None


def certificate(pair, caps, slopes, target, check=None):
    """Явная верхняя оценка с множителем 1 для одной строки кассы"""
    intercept = check["slack_micro"] if check else 0
    rates = check["rates"] if check else {}
    upper_slopes = {key: max(0, slope - rates.get(key, 0)) for key, slope in slopes.items()}
    bound = intercept + sum(upper_slopes[key] * caps[key] for key in slopes)
    return {
        "pair": pair,
        "type": "JOINT_CASH_ROW" if check else "BOX",
        "cash_check": check["id"] if check else None,
        "cash_multiplier": 1 if check else 0,
        "intercept_micro": intercept,
        "residual_box_micro": bound - intercept,
        "max_gain_bound_micro": bound,
        "lower_bound_bp": inverse_capped_sum(caps, upper_slopes, intercept, target),
        "excludes_tie": bound < target,
        "excludes_strict_cross": bound <= target,
    }


def cash_usage(check, shifts):
    return sum((check["rates"].get(key, 0) * shift for key, shift in shifts.items()), Fraction(0))


def normalized_direction(caps, checks, scale=None, whole_bps=False):
    """Масштаб вдоль одного фиксированного направления из всех кассовых строк."""
    direction = {key: limit if scale is None else min(limit, scale) for key, limit in caps.items()}
    if whole_bps:
        direction = {key: Fraction(int(shift)) for key, shift in direction.items()}
    common = min([Fraction(1), *(Fraction(check["slack_micro"], used)
                                 for check in checks if (used := cash_usage(check, direction)) > 0)])
    shifted = {key: value * common for key, value in direction.items()}
    if whole_bps:
        shifted = {key: Fraction(int(value)) for key, value in shifted.items()}
    return {key: value for key, value in shifted.items() if value > 0}


def gain(slopes, shifts):
    return sum((slopes[key] * shift for key, shift in shifts.items()), Fraction(0))


def size(shifts):
    return max(shifts.values(), default=Fraction(0))


def witness_rows(pair, label, initial_gap, sign, slopes, shifts, groups, checks):
    delta = gain(slopes, shifts)
    scenario = [{
        "pair": pair, "scenario": label, "key": key, "shift_bp": shift,
        "adverse_price_move_cents": groups[key]["close_cents"] * shift / 10_000,
        "limit_bps": groups[key]["limit_bps"], "directional_reduction_micro": slopes[key] * shift,
        "pair_gap_micro": initial_gap - sign * delta,
    } for key, shift in sorted(shifts.items())]
    budgets = []
    for check in checks:
        used = cash_usage(check, shifts)
        leftover = check["slack_micro"] - used
        if leftover < 0:
            raise ValueError(f"Witness {pair}/{label} violates {check['id']}")
        budgets.append({
            "pair": pair, "scenario": label, "cash_check": check["id"], "model": check["model"],
            "date": check["date"], "phase": check["phase"], "slack_micro": check["slack_micro"],
            "loss_micro": used, "stressed_slack_micro": leftover, "status": "OK",
        })
    if any(shift < 0 or shift > groups[key]["limit_bps"] for key, shift in shifts.items()):
        raise ValueError(f"Witness {pair}/{label} violates a price limit")
    return scenario, budgets


def pair_bounds(pair, groups, checks, nav):
    left, right = pair.split("-")
    initial_gap = nav[left] - nav[right]
    target = abs(initial_gap)
    sign = 1 if initial_gap >= 0 else -1
    slopes = {}
    for key, group in sorted(groups.items()):
        by_model = group["cost_by_model"]
        slope = sign * (by_model.get(left, 0) - by_model.get(right, 0))
        if slope > 0 and initial_gap:
            slopes[key] = Fraction(slope)
    caps = {key: individual_limit(key, groups[key], checks) for key in slopes}
    box = certificate(pair, caps, slopes, target)
    certificates = [
        box, *(certificate(pair, caps, slopes, target, check) for check in checks
               if any(check["rates"].get(key, 0) > 0 for key in slopes)),
    ]
    tightest = min(certificates, key=lambda row: row["max_gain_bound_micro"])
    safe_lower = max(certificates, key=lambda row: row["lower_bound_bp"] or 0)
    lower = safe_lower["lower_bound_bp"]
    no_touch = tightest["excludes_tie"]

    touch = cross = whole = None
    first_integer = first_whole = integer_upper = None
    if not initial_gap:
        touch = {}
    elif not no_touch:
        if lower is None:
            raise ValueError(f"Missing lower bound for {pair}")
        integer_candidate = int(lower) + 1
        at_lower = normalized_direction(caps, checks, lower)
        at_integer = normalized_direction(caps, checks, integer_candidate)
        full_direction = normalized_direction(caps, checks)
        whole_candidate = normalized_direction(caps, checks, integer_candidate, whole_bps=True)
        if gain(slopes, whole_candidate) > target:
            whole = whole_candidate
            first_whole = integer_candidate
        attempts = (at_lower, at_integer, full_direction, whole_candidate)
        contacts, crossings = [], []
        for shifts in attempts:
            improvement = gain(slopes, shifts)
            if improvement >= target:
                contacts.append({key: value * target / improvement for key, value in shifts.items()})
            if improvement > target:
                crossings.append(shifts)
        touch = min(contacts, key=size, default=None)
        cross = min(crossings, key=size, default=None)
        if cross is not None:
            cross_size = size(cross)
            integer_upper = -(-cross_size.numerator // cross_size.denominator)
            if integer_upper == integer_candidate:
                first_integer = integer_candidate

    touch_upper = size(touch) if touch is not None else None
    exact_touch = lower if lower == touch_upper and touch is not None else None
    if cross is not None:
        status = "CROSS"
    elif no_touch:
        status = "NO"
    elif touch is not None and (tightest["excludes_strict_cross"] or not initial_gap):
        status = "TOUCH"
    else:
        status = "UNKNOWN"

    bounds = {
        "pair": pair, "initial_gap_micro": initial_gap, "joint_status": status,
        "target_gain_micro": target, "useful_keys": len(slopes),
        "box_max_gain_micro": box["max_gain_bound_micro"],
        "box_lower_bound_bp": box["lower_bound_bp"],
        "max_gain_bound_micro": tightest["max_gain_bound_micro"],
        "remaining_gap_bound_micro": max(0, target - tightest["max_gain_bound_micro"]),
        "certificate_check": tightest["cash_check"], "certificate_type": tightest["type"],
        "lower_bound_bp": None if no_touch else lower,
        "lower_bound_certificate_check": safe_lower["cash_check"] if not no_touch else None,
        "touch_upper_bound_bp": touch_upper, "exact_touch_bp": exact_touch,
        "strict_cross_infimum_bp": exact_touch if cross is not None else None,
        "first_integer_cross_bp": first_integer, "integer_cross_upper_bound_bp": integer_upper,
        "first_whole_bp_each_cross_bp": first_whole,
        "cross_witness_max_bp": size(cross) if cross is not None else None,
        "cross_witness_gain_micro": gain(slopes, cross) if cross is not None else None,
    }
    scenarios, cash = [], []
    for label, shifts in (("TOUCH", touch), ("CROSS", cross), ("WHOLE_BP_CROSS", whole)):
        if shifts is not None:
            w, budgets = witness_rows(pair, label, initial_gap, sign, slopes, shifts, groups, checks)
            scenarios.extend(w)
            cash.extend(budgets)
    return bounds, certificates, scenarios, cash


def joint_stress(groups, checks, nav):
    """Сравнивает все три пары на общих для книг ценовых сдвигах

    Сдвиги измеряются в б.п., суммы в микродолларах. Сертификаты кассы
    имеют только заранее заданные множители 0 или 1. Фиксированные
    направления дают допустимых свидетелей без подбора границы
    """
    bounds, certificates, witnesses, cash = [], [], [], []
    for left, right in PAIRS:
        result, certs, moves, budgets = pair_bounds(f"{left}-{right}", groups, checks, nav)
        bounds.append(result)
        certificates.extend(certs)
        witnesses.extend(moves)
        cash.extend(budgets)
    tables = {"joint_bounds.csv": bounds, "joint_certificates.csv": certificates,
              "joint_witnesses.csv": witnesses, "joint_cash.csv": cash}
    rows = {name: [{key: exact(value) for key, value in row.items()} for row in entries]
            for name, entries in tables.items()}
    return {"summary": {row["pair"]: row for row in rows["joint_bounds.csv"]}, "rows": rows}
