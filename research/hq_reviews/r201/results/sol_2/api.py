from collections import Counter, defaultdict
from fractions import Fraction

from r201 import feed


BUDGET_BP = 10
PRICE_FIELDS = (
    "possible_cents", "certain_cents", "possible_bp", "certain_bp",
    "possible_extra_bp", "certain_extra_bp", "possible_extra_cents", "certain_extra_cents",
)


def _ceil(num, den):
    return -(-num // den)


def _visible(c, upper):
    n, total, cap, q0 = (c[key] for key in ("n", "ticks", "cap", "q0"))
    if not n or cap == 0:
        return q0, q0
    if cap >= upper:
        return q0 + n, q0 + n
    low = max(0, _ceil(n * (cap + 1) - total, cap))
    high = min(n, (n * upper - total) // (upper - cap))
    return q0 + low, q0 + high


def _bp(c, price):
    d, mid2 = c["d"], c["mid2"]
    return Fraction(feed.DEN * d * (2 * price - mid2) + 2 * feed.FEE * price, mid2)


def _budget(c, label, price):
    rate = _bp(c, price)
    extra = max(Fraction(0), rate - BUDGET_BP)
    return {
        f"{label}_cents": price,
        f"{label}_bp": str(rate),
        f"{label}_extra_bp": str(extra),
        f"{label}_extra_cents": str(extra * Fraction(c["shares"] * c["mid2"], 2 * feed.DEN)),
    }


def _balanced(n, total):
    if n == 0:
        return []
    floor, remainder = divmod(total, n)
    runs = [[floor, n - remainder]]
    if remainder:
        runs.append([floor + 1, remainder])
    return runs


def _witnesses(n, total, certain):
    possible = _balanced(n, total)
    if not n:
        return possible, []
    worst = _balanced(n - 1, total - certain)
    if worst and worst[-1][0] == certain:
        worst[-1][1] += 1
    else:
        worst.append([certain, 1])
    return possible, worst


def _missing():
    return dict.fromkeys(PRICE_FIELDS) | {
        "status": "UNKNOWN", "reason": "MISSING_AGGREGATE",
        "visible_lo": None, "visible_hi": None, "lo": None, "hi": None,
        "full": "UNKNOWN", "old_full": "UNKNOWN",
        "possible_witness": None, "certain_witness": None,
    }


def threshold(c):
    """Границы цены для всего видимого запроса по известному агрегату"""
    if c is None:
        return _missing()
    if type(c) is not dict:
        raise ValueError("STOP")
    try:
        feed.validate(c)
        feed.require(type(c["d"]) is int and c["g0"] >= c["q0"] and c["g10"] >= c["q10"], "цена")
    except KeyError:
        return _missing()
    except ValueError as exc:
        if str(exc).split(" ", 1)[0] == "UNKNOWN":
            return _missing()
        raise ValueError("STOP") from None

    upper = c["width"] - int(c["tail"])
    visible_lo, visible_hi = _visible(c, upper)
    hi = c["q_hi"] if c["tail"] and visible_hi == c["q10"] else visible_hi
    result = {
        "visible_lo": visible_lo,
        "visible_hi": visible_hi,
        "lo": visible_lo,
        "hi": hi,
        "full": feed.status(c, visible_lo, hi),
        "old_full": feed.status(c, c["q0"], c["q0"]),
    }
    if c["q10"] < c["shares"]:
        unknown = c["q_hi"] == c["shares"]
        return result | dict.fromkeys(PRICE_FIELDS) | {
            "status": "UNKNOWN" if unknown else "PASS",
            "reason": "UNKNOWN_TAIL" if unknown else "INSUFFICIENT_QUANTITY",
            "possible_witness": None,
            "certain_witness": None,
        }

    n, total = c["n"], c["ticks"]
    possible = _ceil(total, n) if n else 0
    certain = min(upper, total - n + 1) if n else 0
    possible_runs, certain_runs = _witnesses(n, total, certain)
    return {
        **result,
        "status": "PASS",
        "reason": None,
        **_budget(c, "possible", c["p0"] + c["d"] * possible),
        **_budget(c, "certain", c["p0"] + c["d"] * certain),
        "possible_witness": possible_runs,
        "certain_witness": certain_runs,
    }


def _task(rows):
    rows = sorted(rows, key=lambda pair: pair[0]["delay_ms"])
    delays = tuple(c["delay_ms"] for c, _ in rows)
    if delays != feed.DELAYS:
        raise ValueError("STOP")
    reports = [report for _, report in rows]
    result = {
        "full": feed.all_delays([report["full"] for report in reports]),
        "old_full": feed.all_delays([report["old_full"] for report in reports]),
        "safe_cents": rows[0][0]["safe"],
    }
    if any(report["certain_cents"] is None for report in reports):
        reasons = {report["reason"] for report in reports}
        if "INSUFFICIENT_QUANTITY" in reasons:
            status, reason = "PASS", "INSUFFICIENT_QUANTITY"
        elif "MISSING_AGGREGATE" in reasons:
            status, reason = "UNKNOWN", "MISSING_AGGREGATE"
        else:
            status, reason = "UNKNOWN", "UNKNOWN_TAIL"
        return result | dict.fromkeys(PRICE_FIELDS) | {"status": status, "reason": reason}
    for label in ("possible", "certain"):
        c, report = max(rows, key=lambda pair: Fraction(pair[1][f"{label}_bp"]))
        result.update(_budget(c, label, report[f"{label}_cents"]))
        result[f"{label}_binding_delay_ms"] = c["delay_ms"]
    return {**result, "status": "PASS", "reason": None}


def _counts(reports):
    full = Counter(row["full"] for row in reports)
    reasons = Counter(row["reason"] for row in reports)
    priced = [row for row in reports if row["certain_cents"] is not None]
    extras = [Fraction(row["certain_extra_bp"]) for row in priced]
    old_full = sum(row["old_full"] == feed.PASS for row in reports)
    return {
        "n": len(reports),
        "old_full": old_full,
        "safe_full": full[feed.PASS],
        "safe_incomplete": full[feed.FAIL],
        "safe_unknown": full[feed.UNKNOWN],
        "newly_guaranteed": full[feed.PASS] - old_full,
        "visible_threshold": len(priced),
        "insufficient_quantity": reasons["INSUFFICIENT_QUANTITY"],
        "unknown_tail": reasons["UNKNOWN_TAIL"],
        "missing_aggregate": reasons["MISSING_AGGREGATE"],
        "certain_above_budget": sum(extra > 0 for extra in extras),
        "possible_above_budget": sum(Fraction(row["possible_extra_bp"]) > 0 for row in priced),
        "max_certain_extra_bp": str(max(extras)) if extras else None,
    }


def study():
    # Лимит фиксируется до получения поздних сумм и количеств
    signal_prices = {row["signal_id"]: feed.terms(row["side"], row["mid2"])[1]
                     for row in feed.signals()}
    cases = {}
    by_task = defaultdict(list)
    by_delay = defaultdict(list)
    by_size = defaultdict(list)
    for c in feed.cases():
        signal, shares = c["signal_id"], c["shares"]
        if c["safe"] != signal_prices[signal]:
            raise ValueError("STOP")
        r = threshold(c)
        cases[c["id"]] = r
        by_task[signal, shares].append((c, r))
        by_delay[c["delay_ms"]].append(r)
        by_size[shares].append(r)
    tasks = {}
    tasks_by_size = defaultdict(list)
    for (signal, shares), rows in by_task.items():
        result = _task(rows)
        tasks[f"{signal}-{shares}"] = result
        tasks_by_size[shares].append(result)
    additions = [key for key, r in tasks.items() if r["full"] == feed.PASS and r["old_full"] != feed.PASS]
    priced = [key for key, r in tasks.items() if r["certain_cents"] is not None]
    largest = max(priced, key=lambda key: Fraction(tasks[key]["certain_extra_bp"]), default=None)
    return {
        "cases": cases,
        "tasks": tasks,
        "summary": {
            "cases": _counts(list(cases.values())),
            "by_delay_ms": {str(k): _counts(v) for k, v in sorted(by_delay.items())},
            "by_size": {str(k): _counts(v) for k, v in sorted(by_size.items())},
            "all_delays": _counts(list(tasks.values())),
            "all_delays_by_size": {str(k): _counts(v) for k, v in sorted(tasks_by_size.items())},
            "newly_guaranteed_tasks": sorted(additions),
            "largest_extra_task": largest,
        },
    }
