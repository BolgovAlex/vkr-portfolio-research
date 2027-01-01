"""Границы недобора на трех прежних задержках R23"""

from collections import Counter
from fractions import Fraction

from r187 import feed


_KEY_FIELDS = ("symbol", "signal_ns", "side")
_SIDES = ("BUY", "SELL")


def _require(ok, label):
    if not ok:
        raise ValueError(f"STOP {label}")


def _range(lo, hi, mid):
    return {"lo": lo, "hi": hi, "lo_usd": str(lo * mid), "hi_usd": str(hi * mid)}


def _worst(by_delay, mid):
    lo = max(r["lo"] for r in by_delay.values())
    hi = max(r["hi"] for r in by_delay.values())
    return {f"worst_{key}": value for key, value in _range(lo, hi, mid).items()}


def _interval(r, signal, shares, offset, delay, mid):
    _require(type(r) is dict, "строка исхода")
    _require(all(k in r for k in _KEY_FIELDS) and feed.key(r) == feed.key(signal), "ключ сигнала")
    key_fields = ("shares", "offset_bp", "delay_ms")
    _require(
        all(type(r.get(k)) is int for k in key_fields)
        and tuple(r[k] for k in key_fields) == (shares, offset, delay),
        "сетка исходов",
    )
    row_mid = r.get("signal_mid_usd")
    _require(type(row_mid) in (Fraction, int) and row_mid == mid, "середина сигнала")
    lo, hi = r.get("q_lo"), r.get("q_hi")
    _require(type(lo) is int and type(hi) is int and 0 <= lo <= hi <= shares, "количество исполнения")
    scope = r.get("scope")
    _require(scope == "VISIBLE_ONLY" or (scope == "COMPLETE" and lo == hi), "охват исполнения")
    case_id = r.get("case_id")
    _require(isinstance(case_id, str) and case_id, "ключ случая")
    return {"case_id": case_id, "scope": scope, **_range(shares - hi, shares - lo, mid)}


def residual(t):
    """Вернуть интервал худшего недобора и сравнение двух способов выбора отступа"""
    _require(type(t) is dict, "формат задачи")
    task_id, shares, signal, orders = (t.get(k) for k in ("task_id", "shares", "signal", "orders"))
    _require(isinstance(task_id, str) and task_id, "ключ задачи")
    _require(type(shares) is int and shares > 0, "размер заявки")
    _require(type(signal) is dict and all(k in signal for k in _KEY_FIELDS), "сигнал")
    _require(signal["side"] in _SIDES, "сторона")
    mid = signal.get("mid_usd")
    _require(type(mid) in (Fraction, int) and mid > 0, "середина сигнала")
    _require(
        type(orders) is dict and all(type(o) is int for o in orders) and set(orders) == set(feed.OFFSETS),
        "сетка отступов",
    )

    by_offset = {}
    seen_orders = set()
    seen_cases = set()
    for offset in feed.OFFSETS:
        group = orders[offset]
        _require(isinstance(group, (list, tuple)) and len(group) == len(feed.DELAYS), "сетка задержек")
        by_delay = {}
        order_id = None
        for delay, r in zip(feed.DELAYS, group, strict=True):
            point = _interval(r, signal, shares, offset, delay, mid)
            key = r.get("order_id")
            _require(isinstance(key, str) and key and key not in seen_orders, "ключ поручения")
            _require(order_id is None or order_id == key, "разные поручения на одном отступе")
            order_id = key
            _require(point["case_id"] not in seen_cases, "повтор случая")
            seen_cases.add(point["case_id"])
            by_delay[str(delay)] = point
        seen_orders.add(order_id)
        by_offset[str(offset)] = {**_worst(by_delay, mid), "by_delay": by_delay}

    best_lo = min(r["worst_lo"] for r in by_offset.values())
    best_hi = min(r["worst_hi"] for r in by_offset.values())
    adaptive_delays = {}
    for delay in map(str, feed.DELAYS):
        bounds = [r["by_delay"][delay] for r in by_offset.values()]
        adaptive_delays[delay] = _range(min(r["lo"] for r in bounds), min(r["hi"] for r in bounds), mid)
    return {
        "task_id": task_id,
        "by_offset": by_offset,
        **{f"best_{key}": value for key, value in _range(best_lo, best_hi, mid).items()},
        "adaptive": {**_worst(adaptive_delays, mid), "by_delay": adaptive_delays},
    }


def _share(count, total):
    return {
        "count": count, "denominator": total,
        "pct": str(Fraction(100 * count, total)) if total else None,
    }


def _status(lo, hi):
    if hi == 0:
        return "ZERO"
    if lo > 0:
        return "MANDATORY"
    return "UNKNOWN"


def _distribution(bounds):
    counts = Counter(_status(lo, hi) for lo, hi in bounds)
    n = counts.total()
    return {
        "status": "COUNTED" if n else "NO_DENOMINATOR",
        **{name: _share(counts[name], n) for name in ("ZERO", "MANDATORY", "UNKNOWN")},
    }


def _profile(rows):
    return {
        "fixed_best": _distribution((r["best_lo"], r["best_hi"]) for r in rows),
        "adaptive": _distribution((r["adaptive"]["worst_lo"], r["adaptive"]["worst_hi"]) for r in rows),
        "by_offset": {
            str(offset): _distribution(
                (r["by_offset"][str(offset)]["worst_lo"], r["by_offset"][str(offset)]["worst_hi"])
                for r in rows
            )
            for offset in feed.OFFSETS
        },
    }


def _record(t):
    remaining = residual(t)
    fixed = feed.fixed(t)
    return {
        **remaining,
        "shares": t["shares"],
        "side": t["signal"]["side"],
        "mid_usd": str(Fraction(t["signal"]["mid_usd"])),
        "budget": feed.any_of(fixed.values()),
        "budget_by_offset": {str(offset): status for offset, status in fixed.items()},
    }


def _comparison(rows):
    lower = sum(r["best_lo"] > r["adaptive"]["worst_lo"] for r in rows)
    upper = sum(r["best_hi"] > r["adaptive"]["worst_hi"] for r in rows)
    same = [
        r for r in rows
        if (r["best_lo"], r["best_hi"]) == (r["adaptive"]["worst_lo"], r["adaptive"]["worst_hi"])
    ]
    n = len(rows)
    matches = {
        offset: _share(sum(
            r["best_lo"] == r["by_offset"][offset]["worst_lo"]
            and r["best_hi"] == r["by_offset"][offset]["worst_hi"]
            for r in rows
        ), n)
        for offset in map(str, feed.OFFSETS)
    }
    return {
        "same_bounds": _share(len(same), n),
        "same_exact": _share(sum(r["best_lo"] == r["best_hi"] for r in same), n),
        "lower_bound_decreases": _share(lower, n),
        "upper_bound_decreases": _share(upper, n),
        "fixed_offset_matches_best": matches,
    }


def _example(r, tasks):
    if r is None:
        return {"status": "NO_CASE", "case": None}
    t = tasks[r["task_id"]]
    limits = t["signal"]["limits"]
    return {
        "status": "FOUND",
        "case": r,
        "limits_usd": {str(offset): str(Fraction(limits[offset])) for offset in feed.OFFSETS},
        "budget_by_delay_ms": {
            str(offset): {
                str(x["delay_ms"]): {
                    "status": feed.outcome(x),
                    "total_bps_signal": str(x["total_bps_signal"]) if x["total_bps_signal"] is not None else None,
                }
                for x in t["orders"][offset]
            }
            for offset in feed.OFFSETS
        },
    }


def study():
    tasks = feed.tasks()
    rows = [_record(t) for t in tasks]
    by_id = {t["task_id"]: t for t in tasks}
    _require(len(by_id) == len(rows), "повтор задачи")
    zero = [r for r in rows if r["best_hi"] == 0]
    missing_budget = [r for r in zero if r["budget"] != feed.PASS]
    known_failure = [r for r in missing_budget if r["budget"] == feed.FAIL]
    counterexample = min(known_failure or missing_budget, key=lambda r: r["task_id"], default=None)
    largest_shares = min(rows, key=lambda r: (-r["best_hi"], r["task_id"]), default=None)
    largest_usd = min(rows, key=lambda r: (-Fraction(r["best_hi_usd"]), r["task_id"]), default=None)
    return {
        "tasks": len(rows),
        "overall": _profile(rows),
        "by_size_side": {
            str(size): {
                side: _profile([r for r in rows if r["shares"] == size and r["side"] == side])
                for side in _SIDES
            }
            for size in feed.SIZES
        },
        "adaptive_vs_fixed": _comparison(rows),
        "budget_given_fixed_zero": {
            "not_proven": _share(len(missing_budget), len(zero)),
            **{
                status: _share(sum(r["budget"] == status for r in zero), len(zero))
                for status in (feed.PASS, feed.FAIL, feed.UNKNOWN)
            },
        },
        "quantity_without_budget_example": _example(counterexample, by_id),
        "largest_fixed_upper_shares": _example(largest_shares, by_id),
        "largest_fixed_upper_usd": _example(largest_usd, by_id),
    }
