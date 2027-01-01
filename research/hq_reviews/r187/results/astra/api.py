"""Граница цены по сигналу и отдельная проверка на сохраненных исходах R23"""

from collections import Counter
from fractions import Fraction as Q
from math import floor

from r187 import feed


BUDGET = 10
FEE = 3
NO_LIMIT = "NO_LIMIT"
STATUSES = (feed.PASS, feed.FAIL, feed.UNKNOWN)
FILLS = ("FULL", "PARTIAL", "REJECT", "UNKNOWN")


def _require(condition):
    if not condition:
        raise ValueError("STOP несовместимые данные R187")


def _cost(mid, price, d):
    return (10000 * d * (price - mid) + FEE * price) / mid


def _tick(bound, d):
    # При продаже минус целая часть отрицательного числа округляет вверх
    return Q(d * floor(100 * d * bound), 100)


def _pick(limits, d, tick):
    safe = [b for b in feed.OFFSETS if d * (limits[b] - tick) <= 0]
    chosen = max(safe, key=lambda b: (d * limits[b], -b), default=None)
    return safe, chosen


def guard(s):
    """Только сведения на сигнале. Порог расхода включен"""
    try:
        key, side = s["signal_id"], s["side"]
        mid, best, limits = s["mid_usd"], s["best_usd"], s["limits"]
    except (KeyError, TypeError):
        raise ValueError("STOP нет сигнала") from None
    _require(isinstance(key, str) and key and side in ("BUY", "SELL"))
    _require(isinstance(limits, dict) and set(limits) == set(feed.OFFSETS))
    _require(all(type(b) is int for b in limits))
    _require(all(type(x) in (int, Q) and x > 0 for x in (mid, best, *limits.values())))
    _require(all((100 * v) % 1 == 0 for v in limits.values()))
    d = 1 if side == "BUY" else -1
    _require(d * (best - mid) >= 0 and limits[0] == best)
    prices = [d * limits[b] for b in feed.OFFSETS]
    _require(prices == sorted(prices))

    cap = mid * Q(10000 + d * BUDGET, 10000 + d * FEE)
    tick = _tick(cap, d)
    safe, chosen = _pick(limits, d, tick)
    return {
        "signal_id": key,
        "cap_usd": str(cap),
        "tick_usd": str(tick),
        "safe_offsets": safe,
        "chosen_offset": chosen,
        "status": NO_LIMIT if chosen is None else "PROTECTED",
    }


def _signals(signals, plans):
    choices = Counter()
    safe = Counter()
    differences = []
    changes = 0
    for s in signals:
        g = plans[s["signal_id"]]
        b = g["chosen_offset"]
        choices[NO_LIMIT if b is None else str(b)] += 1
        safe.update(g["safe_offsets"])
        d = 1 if s["side"] == "BUY" else -1
        mid = s["mid_usd"]
        tick = Q(g["tick_usd"])
        worse = tick + Q(d, 100)
        _require(_cost(mid, tick, d) <= BUDGET < _cost(mid, worse, d))
        naive = _tick(mid * Q(10000 + d * (BUDGET - FEE), 10000), d)
        changes += _pick(s["limits"], d, naive)[1] != b
        if naive != tick:
            differences.append({
                **g, "mid_usd": str(mid), "best_usd": str(s["best_usd"]),
                "limits_usd": {str(k): str(v) for k, v in s["limits"].items()},
                "naive_tick_usd": str(naive), "naive_bp": str(_cost(mid, naive, d)),
                "tick_bp": str(_cost(mid, tick, d)),
                "worse_usd": str(worse), "worse_bp": str(_cost(mid, worse, d)),
            })
    return {
        "n": len(signals),
        "safe_counts": {str(b): safe[b] for b in feed.OFFSETS},
        "chosen_counts": {str(b): choices[str(b)] for b in (*feed.OFFSETS, NO_LIMIT)},
        "naive_chosen_changes": changes,
        "naive_tick_changes": len(differences),
        "examples": differences,
    }


def _evaluate(t, g):
    s, orders = t["signal"], t["orders"]
    _require(g["signal_id"] == s["signal_id"] and set(orders) == set(feed.OFFSETS))
    for b, group in orders.items():
        _require(tuple(r["delay_ms"] for r in group) == feed.DELAYS)
        for r in group:
            _require(r["offset_bp"] == b and r["shares"] == t["shares"])
            _require(feed.key(r) == feed.key(s) and r["signal_mid_usd"] == s["mid_usd"])
            _require(r["arrival_ns"] - r["signal_ns"] == r["delay_ms"] * 1000000)
    fixed = feed.fixed(t)
    b = g["chosen_offset"]
    rows = [] if b is None else orders[b]
    d = 1 if s["side"] == "BUY" else -1
    for r in rows:
        if r["q_lo"] > 0:
            _require(d * (r["vwap_usd"] - s["limits"][b]) <= 0)
            _require(_cost(s["mid_usd"], r["vwap_usd"], d) == r["total_bps_signal"] <= BUDGET)
    return {
        "task": t,
        "offset": b,
        "guarded": NO_LIMIT if b is None else fixed[b],
        "positive": NO_LIMIT if b is None else feed.all_of(feed.outcome(r, full=False) for r in rows),
        "fills": [r["status"] for r in rows],
        "fixed": fixed,
        "retrospective": feed.any_of(fixed.values()),
    }


def _rate(n, total):
    return {"count": n, "base": total, "share": str(Q(n, total)) if total else None}


def _counts(values, keys):
    counts = Counter(values)
    return {k: counts[k] for k in keys}


def _summary(group):
    n = len(group)
    guard_statuses = (*STATUSES, NO_LIMIT)
    chosen = _counts((r["guarded"] for r in group), guard_statuses)
    known = _counts((r["retrospective"] for r in group), STATUSES)
    joint = {
        status: _counts((r["guarded"] for r in group if r["retrospective"] == status),
                        guard_statuses)
        for status in STATUSES
    }
    _require(chosen[feed.PASS] == joint[feed.PASS][feed.PASS])
    return {
        "tasks": n,
        "guarded": chosen,
        "retrospective": known,
        "retrospective_by_guarded": joint,
        "guarded_pass": _rate(chosen[feed.PASS], n),
        "guarded_upper": _rate(chosen[feed.PASS] + chosen[feed.UNKNOWN], n),
        "retrospective_pass": _rate(known[feed.PASS], n),
        "retrospective_upper": _rate(known[feed.PASS] + known[feed.UNKNOWN], n),
        "confirmed_gap": _rate(known[feed.PASS] - chosen[feed.PASS], n),
        "positive_only": _counts((r["positive"] for r in group), guard_statuses),
        "any_reject": sum("REJECT" in r["fills"] for r in group),
        "partial_without_reject": sum("PARTIAL" in r["fills"] and "REJECT" not in r["fills"]
                                      for r in group),
        "fills": _counts((f for r in group for f in r["fills"]), FILLS),
    }


def _example(item):
    t = item["task"]
    b = item["offset"]
    passed = [k for k in feed.OFFSETS if item["fixed"][k] == feed.PASS]
    show = {b, *passed[:1]}
    return {
        "task_id": t["task_id"],
        "chosen_offset": b,
        "chosen_status": item["guarded"],
        "fixed": {str(k): v for k, v in item["fixed"].items()},
        "limits_usd": {str(k): str(v) for k, v in t["signal"]["limits"].items()},
        "outcomes": {
            str(k): {
                str(r["delay_ms"]): {
                    "case_id": r["case_id"], "status": r["status"], "scope": r["scope"],
                    "q_lo": r["q_lo"], "q_hi": r["q_hi"],
                    "t_bp": str(r["total_bps_signal"]) if r["q_lo"] else None,
                }
                for r in group
            }
            for k, group in t["orders"].items() if k in show
        },
    }


def study():
    signals = feed.signals()
    index = {s["signal_id"]: s for s in signals}
    _require(len(index) == len(signals))
    # Фиксируем границы и выбор для всех сигналов до первого доступа к исходам
    plans = {key: guard(s) for key, s in index.items()}
    before = _signals(signals, plans)

    results = []
    pending = {(key, size) for key in index for size in feed.SIZES}
    for t in feed.tasks():
        key = t["signal"]["signal_id"]
        pair = key, t["shares"]
        _require(pair in pending and t["signal"] == index[key])
        pending.remove(pair)
        results.append(_evaluate(t, plans[key]))
    _require(not pending)

    examples = {}
    for item in results:
        if item["guarded"] == feed.PASS:
            label = "full"
        elif item["retrospective"] == feed.PASS and item["guarded"] == feed.FAIL:
            label = "reject" if "REJECT" in item["fills"] else "partial"
        elif item["retrospective"] == feed.UNKNOWN:
            label = "unknown"
        else:
            continue
        if label not in examples:
            examples[label] = _example(item)
    return {
        "signals": before,
        "all": _summary(results),
        "by_size": {
            str(n): _summary([r for r in results if r["task"]["shares"] == n])
            for n in feed.SIZES
        },
        "by_delay_ms": {
            str(delay): _counts((r["fills"][i] for r in results if r["fills"]), FILLS)
            for i, delay in enumerate(feed.DELAYS)
        },
        "examples": examples,
        "limits": "Одна сессия Nasdaq, альтернативы R23. Защита цены не гарантирует количество",
    }
