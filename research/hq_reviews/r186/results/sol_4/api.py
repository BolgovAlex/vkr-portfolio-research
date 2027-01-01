"""Границы издержек по видимой части немедленной лимитной заявки"""

from collections import Counter, defaultdict
from fractions import Fraction
from math import ceil, floor

from r186 import feed


BP = 10_000
FEE_BP = 3
THRESHOLD_BP = 10
DIRECTION = {"BUY": 1, "SELL": -1}
TRANSITIONS = {
    "FULL": ("FULL",),
    "PARTIAL": ("FULL", "PARTIAL", "UNKNOWN"),
    "REJECT": ("REJECT",),
}
EVENTS = ("a_over", "t_over", "a_le_10_t_over_10")
SIZES = (100, 500, 2_000, 10_000)
DELAYS = (0, 100, 1_000)


def _rates(r, price):
    direction = DIRECTION[r["side"]]
    signal_mid, arrival_mid = r["signal_mid_usd"], r["arrival_mid_usd"]
    a = BP * direction * (price - arrival_mid) / arrival_mid
    t = (BP * direction * (price - signal_mid) + FEE_BP * price) / signal_mid
    return a, t


def depth(r):
    """Вернуть точные ставки видимой части и исходные границы количества"""
    if not isinstance(r, dict):
        raise ValueError("STOP")
    try:
        case_id, status, scope = r["case_id"], r["status"], r["scope"]
        l1_status = r["l1_status"]
        q_lo, q_hi, shares = r["q_lo"], r["q_hi"], r["shares"]
        if not (
            isinstance(case_id, str)
            and case_id
            and status in TRANSITIONS.get(l1_status, ())
            and all(type(q) is int for q in (q_lo, q_hi, shares))
            and 0 <= q_lo <= q_hi <= shares
            and shares > 0
            and r["side"] in DIRECTION
        ):
            raise ValueError("STOP")
        if status == "UNKNOWN":
            if scope != "VISIBLE_ONLY" or r["reason"] != "DEPTH" or not 0 < q_lo < q_hi:
                raise ValueError("STOP")
        elif scope != "COMPLETE" or q_lo != q_hi:
            raise ValueError("STOP")
        if (
            (status == "FULL" and q_lo != shares)
            or (status == "PARTIAL" and not 0 < q_lo < shares)
            or (status == "REJECT" and (q_lo != 0 or r["vwap_usd"] is not None))
        ):
            raise ValueError("STOP")
        a = t = None
        if q_lo:
            if not all(
                isinstance(r[key], Fraction) and r[key] > 0
                for key in ("signal_mid_usd", "arrival_mid_usd", "vwap_usd")
            ):
                raise ValueError("STOP")
            a, t = _rates(r, r["vwap_usd"])
    except (KeyError, TypeError):
        raise ValueError("STOP") from None

    return {
        "case_id": case_id,
        "status": status,
        "scope": scope,
        "l1_status": l1_status,
        "q_lo": q_lo,
        "q_hi": q_hi,
        "a_floor_bp": None if a is None else str(a),
        "t_floor_bp": None if t is None else str(t),
        "certain_a_over": None if a is None else a > THRESHOLD_BP,
        "certain_t_over": None if t is None else t > THRESHOLD_BP,
        "may_change_qty": q_hi > q_lo,
    }


def _worst_vwap(r, at_signal):
    """Ограничить цену VWAP при заполнении всего возможного остатка по лимиту"""
    direction = DIRECTION[r["side"]]
    signal_mid = r["signal_mid_usd"]
    if (
        at_signal["q_lo"] <= 0
        or at_signal["arrival_mid_usd"] != signal_mid
        or at_signal["signal_mid_usd"] != signal_mid
        or at_signal["side"] != r["side"]
        or at_signal["offset_bp"] != r["offset_bp"]
        or at_signal["shares"] != r["shares"]
        or at_signal["signal_ns"] != r["signal_ns"]
    ):
        raise ValueError("STOP")
    best = signal_mid + direction * at_signal["spread_usd"] / at_signal["q_lo"]
    cents = best * (BP + direction * r["offset_bp"]) / 100
    limit = Fraction(floor(cents) if direction == 1 else ceil(cents), 100)
    price, lo, hi = r["vwap_usd"], r["q_lo"], r["q_hi"]
    if limit <= 0 or direction * (limit - price) <= 0:
        raise ValueError("STOP")
    return (lo * price + (hi - lo) * limit) / hi


def _events(r, worst):
    """Вернуть пары признаков «гарантировано» и «не исключено»"""
    a_lo, t_lo = _rates(r, r["vwap_usd"])
    a_hi, t_hi = _rates(r, worst)
    direction = DIRECTION[r["side"]]
    price_at_a_limit = r["arrival_mid_usd"] * (1 + Fraction(direction * THRESHOLD_BP, BP))
    worst_under_a = min(worst, price_at_a_limit) if direction == 1 else max(worst, price_at_a_limit)
    _, t_under_a = _rates(r, worst_under_a)
    return {
        "a_over": (a_lo > THRESHOLD_BP, a_hi > THRESHOLD_BP),
        "t_over": (t_lo > THRESHOLD_BP, t_hi > THRESHOLD_BP),
        "a_le_10_t_over_10": (
            a_hi <= THRESHOLD_BP < t_lo,
            a_lo <= THRESHOLD_BP < t_under_a,
        ),
    }


def _summarize(cases):
    transition_counts = Counter((r["l1_status"], r["status"]) for r, _ in cases)
    complete = [events for r, events in cases if r["scope"] == "COMPLETE" and events is not None]
    unknown = [events for r, events in cases if r["scope"] == "VISIBLE_ONLY"]
    positive = len(complete) + len(unknown)
    extra_depth = [r for r, _ in cases if r["depth_usd"] > 0]
    bounds = {}
    for name in EVENTS:
        exact = sum(events[name][0] for events in complete)
        certain = sum(events[name][0] for events in unknown)
        not_ruled_out = sum(events[name][1] for events in unknown)
        bounds[name] = {
            "complete_count": exact,
            "unknown_lower_count": certain,
            "unknown_upper_count": not_ruled_out,
            "lower_count": exact + certain,
            "upper_count": exact + not_ruled_out,
        }
    return {
        "cases": len(cases),
        "visible_positive": positive,
        "complete_positive": len(complete),
        "unknown": len(unknown),
        "l1_to_visible": {
            l1: {status: transition_counts[l1, status] for status in statuses}
            for l1, statuses in TRANSITIONS.items()
        },
        "visible_deeper_price_count": len(extra_depth),
        "visible_deeper_price_unchanged_status_count": sum(
            r["l1_status"] == r["status"] for r in extra_depth
        ),
        "mean_depth_usd_per_visible_positive": (
            str(sum((r["depth_usd"] for r in extra_depth), Fraction(0)) / positive)
            if positive else None
        ),
        "bounds": bounds,
    }


def study():
    """Разобрать готовые альтернативные случаи без нового исполнения"""
    rows = feed.cases()
    by_order_delay = {(r["order_id"], r["delay_ms"]): r for r in rows}
    if (
        len(rows) != 2_592
        or len({r["order_id"] for r in rows}) != 864
        or len(by_order_delay) != len(rows)
        or len({r["case_id"] for r in rows}) != len(rows)
    ):
        raise ValueError("STOP")
    cases = []
    groups = defaultdict(list)
    example = None
    for r in rows:
        result = depth(r)
        if (
            r["shares"] not in SIZES
            or r["delay_ms"] not in DELAYS
            or r["arrival_ns"] != r["signal_ns"] + 1_000_000 * r["delay_ms"]
            or result["a_floor_bp"] != _fraction_text(r["slippage_bps_arrival"])
            or result["t_floor_bp"] != _fraction_text(r["total_bps_signal"])
            or r["depth_usd"] < 0
        ):
            raise ValueError("STOP")
        events = None
        if r["q_lo"]:
            worst = r["vwap_usd"]
            if result["may_change_qty"]:
                signal = by_order_delay.get((r["order_id"], 0))
                if signal is None:
                    raise ValueError("STOP")
                worst = _worst_vwap(r, signal)
            events = _events(r, worst)
        cases.append((r, events))
        groups[r["shares"], r["delay_ms"]].append((r, events))
        if (
            r["shares"] == SIZES[0]
            and r["l1_status"] == "PARTIAL"
            and r["status"] == "FULL"
            and (example is None or r["case_id"] < example["case_id"])
        ):
            example = {**result, "depth_usd": str(r["depth_usd"])}
    return {
        "status": "OK",
        "threshold_bp": THRESHOLD_BP,
        "fee_bp": FEE_BP,
        "overall": _summarize(cases),
        "by_size_delay": [
            {"shares": shares, "delay_ms": delay, **_summarize(groups[shares, delay])}
            for shares in SIZES
            for delay in DELAYS
        ],
        "first_level_example": example,
    }


def _fraction_text(value):
    return None if value is None else str(value)
