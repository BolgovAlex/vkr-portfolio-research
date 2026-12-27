"""Денежные разрывы при сохранении количества каждой заявки"""

from collections import defaultdict
from fractions import Fraction


MICRO_PER_CENT = 10_000
BP_PER_ONE = 10_000
FEE_BP = 3
CENTS = "CENTS_PER_SHARE"
BASIS_POINTS = "BASIS_POINTS"
PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))


def exact(value):
    if isinstance(value, Fraction):
        return value.numerator if value.denominator == 1 else str(value)
    return value


def _exposures(orders, unit):
    grouped = defaultdict(list)
    for row in orders:
        fill = row["fill"]
        if not fill:
            continue
        close = row["close_cents"]
        if fill > 0:
            side, margin = "buy", row["limit_cents"] - close
            micro_per_cent = MICRO_PER_CENT + FEE_BP
        else:
            side, margin = "sell", close - row["limit_cents"]
            micro_per_cent = MICRO_PER_CENT - FEE_BP
        cents_per_unit = Fraction(1) if unit == CENTS else Fraction(close, BP_PER_ONE)
        cap = margin / cents_per_unit
        rate = abs(fill) * micro_per_cent * cents_per_unit
        key = (row["date"], row["security_id"], side)
        grouped[key].append((row["model"], cap, rate))
    return grouped


def _pair_keys(grouped, left, right, unit):
    for (date, security_id, side), exposures in sorted(grouped.items()):
        selected = [(model, cap, rate) for model, cap, rate in exposures if model in (left, right)]
        if not selected:
            continue
        rate_left = sum(rate for model, _, rate in selected if model == left)
        rate_right = sum(rate for model, _, rate in selected if model == right)
        net_rate = rate_left - rate_right
        shared_cap = min(cap for _, cap, _ in exposures)
        yield {
            "pair": f"{left}-{right}", "unit": unit, "date": date, "security_id": security_id, "side": side,
            "left_loss_rate_micro": rate_left, "right_loss_rate_micro": rate_right,
            "net_loss_rate_micro": net_rate, "shared_all_books_local_cap": shared_cap,
            "pair_local_cap": min(cap for _, cap, _ in selected),
            "shared_local_min_witness_shift": shared_cap if net_rate > 0 else 0,
            "shared_local_max_witness_shift": shared_cap if net_rate < 0 else 0,
            "left_independent_local_loss_max_micro": sum(
                cap * rate for model, cap, rate in selected if model == left
            ),
            "right_independent_local_loss_max_micro": sum(
                cap * rate for model, cap, rate in selected if model == right
            ),
        }


def _interval(pair, unit, mode, baseline, low, high, **parameters):
    return {
        "pair": pair, "unit": unit, "mode": mode, "baseline_gap_micro": baseline,
        "min_gap_micro": low, "max_gap_micro": high,
        "can_reverse": (baseline > 0 and low < 0) or (baseline < 0 and high > 0),
        "can_tie": low <= 0 <= high,
        "uniform_cap": None, "bound_inclusive": True,
        "net_loss_rate_micro": None, "uniform_gap_at_cap_micro": None,
        "uniform_zero_case": None, "uniform_zero_shift": None,
        "uniform_zero_on_whole_cents": None,
        **parameters,
    }


def _pair_intervals(keys, pair, unit, baseline):
    pair_cap = min((row["pair_local_cap"] for row in keys), default=None)
    left_rate = sum(row["left_loss_rate_micro"] for row in keys)
    right_rate = sum(row["right_loss_rate_micro"] for row in keys)
    net_rate = left_rate - right_rate

    edge_gap = baseline - net_rate * pair_cap if pair_cap is not None else baseline
    zero_shift = Fraction(baseline, net_rate) if net_rate else None
    zero_in_range = zero_shift is not None and 0 <= zero_shift and pair_cap is not None and zero_shift <= pair_cap
    if zero_in_range:
        zero_case = "POINT"
    else:
        zero_case = "ALL" if not net_rate and not baseline else "NONE"
    whole_cents_tie = None
    if unit == CENTS:
        whole_cents_tie = zero_case == "ALL" or (
            zero_shift is not None and zero_in_range and zero_shift.denominator == 1
        )
    yield _interval(
        pair, unit, "UNIFORM_PAIR", baseline, min(baseline, edge_gap), max(baseline, edge_gap),
        uniform_cap=pair_cap, uniform_gap_at_cap_micro=edge_gap if pair_cap is not None else None,
        net_loss_rate_micro=net_rate, uniform_zero_case=zero_case,
        uniform_zero_shift=zero_shift if zero_in_range else None, uniform_zero_on_whole_cents=whole_cents_tie,
    )

    cap = pair_cap if pair_cap is not None else 0
    net_rates = [row["net_loss_rate_micro"] for row in keys]
    min_shared = baseline - cap * sum(rate for rate in net_rates if rate > 0)
    max_shared = baseline - cap * sum(rate for rate in net_rates if rate < 0)
    yield _interval(
        pair, unit, "SHARED_KEYS_PAIR_CAP", baseline, min_shared, max_shared, uniform_cap=pair_cap
    )

    min_local = baseline - sum(row["net_loss_rate_micro"] * row["shared_local_min_witness_shift"] for row in keys)
    max_local = baseline - sum(row["net_loss_rate_micro"] * row["shared_local_max_witness_shift"] for row in keys)
    yield _interval(pair, unit, "SHARED_KEYS_ALL_BOOKS_LOCAL", baseline, min_local, max_local)

    yield _interval(
        pair, unit, "INDEPENDENT_PAIR_CAP", baseline,
        baseline - cap * left_rate, baseline + cap * right_rate, uniform_cap=pair_cap,
    )
    left_local_loss = sum(row["left_independent_local_loss_max_micro"] for row in keys)
    right_local_loss = sum(row["right_independent_local_loss_max_micro"] for row in keys)
    yield _interval(
        pair, unit, "INDEPENDENT_ORDER_LOCAL", baseline, baseline - left_local_loss, baseline + right_local_loss
    )


def pair_stress(orders, nav, end):
    """Сравнивает зафиксированные решения и строит достижимые границы разрыва"""
    intervals, key_rows = [], []
    gaps = {f"{left}-{right}": nav[left] - nav[right] for left, right in PAIRS}
    for unit in (CENTS, BASIS_POINTS):
        grouped = _exposures(orders, unit)
        for left, right in PAIRS:
            pair = f"{left}-{right}"
            keys = list(_pair_keys(grouped, left, right, unit))
            intervals.extend(_pair_intervals(keys, pair, unit, gaps[pair]))
            key_rows.extend(keys)

    intervals = [{field: exact(value) for field, value in row.items()} for row in intervals]
    key_rows = [{field: exact(value) for field, value in row.items()} for row in key_rows]
    return {
        "summary": {
            "end": end, "gap_unit": "MICRO_USD", "scope": "UNCHANGED_RECORDED_FILLS",
            "baseline_gaps_micro": gaps, "intervals": intervals,
        },
        "rows": {"pair_stress_intervals.csv": intervals, "pair_stress_keys.csv": key_rows},
    }
