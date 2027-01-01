"""Подтверждение полного объема и бюджета на заданной сетке задержек"""

from collections import Counter
from fractions import Fraction as Q

from r187 import feed


STATUSES = (feed.PASS, feed.FAIL, feed.UNKNOWN)
BUDGET_BP = 10
SIGNAL_FIELDS = (
    ("symbol", "symbol"),
    ("side", "side"),
    ("signal_ns", "signal_ns"),
    ("mid_usd", "signal_mid_usd"),
)


def _require(ok, label):
    if not ok:
        raise ValueError("STOP " + label)


def _check(t):
    _require(type(t) is dict, "формат задачи")
    task_id, shares, orders = (t.get(k) for k in ("task_id", "shares", "orders"))
    _require(
        isinstance(task_id, str) and task_id and type(shares) is int and shares > 0,
        "ключ или размер",
    )
    _require(
        type(orders) is dict
        and all(type(o) is int for o in orders)
        and set(orders) == set(feed.OFFSETS),
        "сетка отступов",
    )
    signal = t.get("signal", {})
    _require(type(signal) is dict, "формат сигнала")
    case_ids = set()
    order_ids = set()
    for offset in feed.OFFSETS:
        rows = orders[offset]
        _require(
            type(rows) is list
            and len(rows) == len(feed.DELAYS)
            and all(type(r) is dict and type(r.get("delay_ms")) is int for r in rows)
            and tuple(r["delay_ms"] for r in rows) == feed.DELAYS,
            "сетка задержек",
        )
        order_id = rows[0].get("order_id")
        _require(isinstance(order_id, str) and order_id and order_id not in order_ids, "ключ отступа")
        order_ids.add(order_id)
        for r in rows:
            case_id = r.get("case_id")
            _require(isinstance(case_id, str) and case_id and case_id not in case_ids, "ключ случая")
            case_ids.add(case_id)
            _require(
                r.get("order_id") == order_id
                and type(r.get("offset_bp")) is int
                and r["offset_bp"] == offset
                and type(r.get("shares")) is int
                and r["shares"] == shares,
                "связь поручения",
            )
            for sk, rk in SIGNAL_FIELDS:
                _require(sk not in signal or r.get(rk) == signal[sk], "связь с сигналом")
            if "arrival_ns" in r:
                _require(
                    type(r.get("signal_ns")) is int
                    and type(r["arrival_ns"]) is int
                    and r["arrival_ns"] == r["signal_ns"] + 1_000_000 * r["delay_ms"],
                    "время прихода",
                )
            lo, hi, scope, status, cost = (
                r.get(k) for k in ("q_lo", "q_hi", "scope", "status", "total_bps_signal")
            )
            _require(type(lo) is int and type(hi) is int and 0 <= lo <= hi <= shares, "количество")
            if scope == "VISIBLE_ONLY":
                _require(status == "UNKNOWN" and lo < hi, "видимая глубина")
            else:
                exact = "FULL" if lo == shares else "REJECT" if lo == 0 else "PARTIAL"
                _require(scope == "COMPLETE" and lo == hi and status == exact, "статус исполнения")
            _require(type(cost) in (int, Q) if lo else cost is None, "ставка исполнения")
            if lo and "total_usd" in r:
                mid, total = r.get("signal_mid_usd"), r["total_usd"]
                _require(
                    type(mid) in (int, Q)
                    and mid > 0
                    and type(total) in (int, Q)
                    and cost * lo * mid == 10000 * total,
                    "денежная база сигнала",
                )


def _cause(r):
    quantity = r["q_lo"] == 0 or r["q_hi"] < r["shares"]
    price = r["q_lo"] > 0 and r["total_bps_signal"] > BUDGET_BP
    return quantity, price


def _cause_label(quantity, price, neither):
    if quantity and price:
        return "both"
    if quantity:
        return "quantity"
    if price:
        return "price"
    return neither


def verdict(t):
    _check(t)
    orders = t["orders"]
    by_offset = feed.fixed(t)
    price_by_offset = feed.fixed(t, full=False)
    by_delay = {
        delay: feed.any_of(feed.outcome(orders[o][i]) for o in feed.OFFSETS)
        for i, delay in enumerate(feed.DELAYS)
    }
    fixed = feed.any_of(by_offset.values())
    blockers, causes = {}, {}
    for offset in feed.OFFSETS:
        status = by_offset[offset]
        rows = orders[offset]
        key = str(offset)
        reasons = [_cause(r) for r in rows]
        causes[key] = {
            "quantity": any(quantity for quantity, _ in reasons),
            "price": any(price for _, price in reasons),
            "both_on_same_delay": any(quantity and price for quantity, price in reasons),
        }
        blockers[key] = None
        if status != feed.PASS:
            blocker = next(r for r in rows if feed.outcome(r) == status)
            quantity, price = _cause(blocker)
            blockers[key] = {
                "case_id": blocker["case_id"],
                "delay_ms": blocker["delay_ms"],
                "status": status,
                "quantity": quantity,
                "price": price,
            }
    failed_task_cause = None
    if fixed == feed.FAIL:
        failed_task_cause = _cause_label(
            all(item["quantity"] for item in causes.values()),
            all(item["price"] for item in causes.values()),
            "mixed",
        )
    return {
        "task_id": t["task_id"],
        "by_offset": {str(k): v for k, v in by_offset.items()},
        "fixed": fixed,
        "adaptive": feed.all_of(by_delay.values()),
        "price_only": feed.any_of(price_by_offset.values()),
        "passing_offsets": [o for o in feed.OFFSETS if by_offset[o] == feed.PASS],
        "unknown_offsets": [o for o in feed.OFFSETS if by_offset[o] == feed.UNKNOWN],
        "by_delay": {str(k): v for k, v in by_delay.items()},
        "price_by_offset": {str(k): v for k, v in price_by_offset.items()},
        "blockers": blockers,
        "offset_causes": causes,
        "failed_task_cause": failed_task_cause,
    }


def _share(numerator, denominator):
    return {
        "numerator": numerator,
        "denominator": denominator,
        "fraction": str(Q(numerator, denominator)) if denominator else None,
    }


def _distribution(statuses):
    counts = Counter(statuses)
    n = sum(counts.values())
    return {
        "n": n,
        "counts": {s: counts[s] for s in STATUSES},
        "shares": {s: _share(counts[s], n) for s in STATUSES},
        "lower": _share(counts[feed.PASS], n),
        "upper": _share(counts[feed.PASS] + counts[feed.UNKNOWN], n),
    }


def _transition(records, control):
    counts = Counter((r["fixed"], r[control]) for r in records)
    return {f: {s: counts[f, s] for s in STATUSES} for f in STATUSES}


def _summary(records):
    return {
        **{key: _distribution(r[key] for r in records) for key in ("fixed", "adaptive", "price_only")},
        "fixed_to_adaptive": _transition(records, "adaptive"),
        "fixed_to_price_only": _transition(records, "price_only"),
    }


def _breakdown(records):
    offsets = {}
    for offset in feed.OFFSETS:
        key = str(offset)
        failed = [r["offset_causes"][key] for r in records if r["by_offset"][key] == feed.FAIL]
        count = Counter(_cause_label(r["quantity"], r["price"], "unexplained") for r in failed)
        _require(count["unexplained"] == 0, "причина провала")
        together = sum(r["both_on_same_delay"] for r in failed)
        offsets[key] = {
            "failed": len(failed),
            "quantity_only": count["quantity"],
            "price_only": count["price"],
            "both": count["both"],
            "both_on_same_delay": together,
            "both_only_across_delays": count["both"] - together,
        }
    causes = Counter(r["failed_task_cause"] for r in records)
    return {
        "by_offset": offsets,
        "failed_tasks": {k: causes[k] for k in ("quantity", "price", "both", "mixed")},
    }


def _example(task, result):
    cases = {}
    for offset in feed.OFFSETS:
        cases[str(offset)] = [
            {
                "case_id": row["case_id"],
                "delay_ms": row["delay_ms"],
                "scope": row["scope"],
                "q_lo": row["q_lo"],
                "q_hi": row["q_hi"],
                "t_bp": None if row["total_bps_signal"] is None else str(row["total_bps_signal"]),
                "full": feed.outcome(row),
                "price_only": feed.outcome(row, full=False),
            }
            for row in task["orders"][offset]
        ]
    return {"shares": task["shares"], "verdict": result, "cases": cases}


def study():
    tasks = feed.tasks()
    results = [verdict(t) for t in tasks]
    _require(len({r["task_id"] for r in results}) == len(results), "повтор задачи")
    paired = list(zip(tasks, results, strict=True))
    examples = {}
    same_wide = best_wide = 0
    for task, result in paired:
        for i, delay in enumerate(feed.DELAYS):
            wide = feed.outcome(task["orders"][100][i])
            same_wide += feed.outcome(task["orders"][10][i]) == wide
            best_wide += result["by_delay"][str(delay)] == wide
        for control in ("adaptive", "price_only"):
            fixed, other = result["fixed"], result[control]
            key = f"{control}_{fixed}_to_{other}"
            if fixed != other and key not in examples:
                examples[key] = _example(task, result)

    return {
        **_summary(results),
        "by_offset": {
            str(o): _distribution(r["by_offset"][str(o)] for r in results) for o in feed.OFFSETS
        },
        "by_size": {
            str(size): _summary([r for t, r in paired if t["shares"] == size]) for size in feed.SIZES
        },
        "by_side": {
            side: _summary([r for t, r in paired if t["signal"]["side"] == side])
            for side in ("BUY", "SELL")
        },
        "failure_reasons": _breakdown(results),
        "delay_comparison": {
            "task_delays": len(results) * len(feed.DELAYS),
            "offset_10_equals_100": same_wide,
            "best_by_delay_equals_100": best_wide,
        },
        "examples": examples,
    }
