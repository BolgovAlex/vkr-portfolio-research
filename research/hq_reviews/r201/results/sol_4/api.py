"""Ценовой запрет на невидимый хвост для сохраненного агрегата R201"""

from collections import Counter, defaultdict
from math import isqrt

from r201 import feed


def _ceil_div(x, y):
    return -(-x // y)


def _triangle(k):
    return k * (k - 1) // 2


def _visible(n, total, cap, top, distinct=0):
    """Границы числа цен до cap при нижней границе числа различных цен"""
    if n == 0:
        return (0, 0) if distinct == 0 else None
    gap = _triangle(distinct)
    if distinct > min(n, top) or not n + gap <= total <= n * top - gap:
        return None
    if cap == 0:
        return 0, 0
    if cap >= top:
        return n, n

    spans = []
    for cheap in range(max(0, distinct - (top - cap)), min(distinct, cap) + 1):
        dear = distinct - cheap
        gap = _triangle(cheap) + _triangle(dear)
        low = max(cheap, _ceil_div(n * (cap + 1) + gap - total, cap))
        high = min(n - dear, (n * top - gap - total) // (top - cap))
        if low <= high:
            spans.append((low, high))
    return (min(lo for lo, _ in spans), max(hi for _, hi in spans)) if spans else None


def _first_tail_tick(n, total, distinct=0):
    if not n:
        # q0 уже точное количество до p0 включительно
        return 1
    min_last = max(distinct, _ceil_div(total + _triangle(distinct), n))
    return min_last + 1


def _distinct_with_gain(gain):
    return (1 + isqrt(1 + 8 * gain)) // 2


def _prefix_level_upper(c):
    q0, p0 = c["q0"], c["p0"]
    gain = c["d"] * (q0 * p0 - c["g0"])
    limit = min(q0, _distinct_with_gain(gain))
    if c["d"] == 1:
        # Цены покупки положительны, поэтому расстояние до p0 не больше p0 - 1
        limit = min(limit, _distinct_with_gain(q0 * (p0 - 1) - gain))
    return limit


def _ten_prices(c, top, strict_hi):
    prefix_upper = _prefix_level_upper(c)
    distinct = max(0, 10 - prefix_upper)
    bounds = _visible(c["n"], c["ticks"], c["cap"], top, distinct)
    if bounds is None:
        return {
            "status": "STOP",
            "reason": "TEN_PRICES_INCOMPATIBLE",
            "prefix_levels_upper": prefix_upper,
            "increment_levels_lower": distinct,
        }

    lo, hi = (c["q0"] + q for q in bounds)
    tick = _first_tail_tick(c["n"], c["ticks"], distinct)
    possible = tick <= c["cap"]
    final_hi = c["q_hi"] if possible else hi
    return {
        "status": "PASS",
        "prefix_levels_upper": prefix_upper,
        "increment_levels_lower": distinct,
        "first_tail_tick_lower": tick,
        "visible_lo": lo,
        "visible_hi": hi,
        "tail_not_ruled_out": possible,
        "refined_hi": final_hi,
        "refined_full": feed.status(c, lo, final_hi),
        "tightens_hi": final_hi < strict_hi,
    }


def tail(c):
    """Уточнить верхнюю границу по строгой очередности цен за видимым краем"""
    try:
        feed.validate(c)
    except KeyError:
        return {"status": "UNKNOWN", "reason": "нет поля агрегата"}
    except TypeError:
        if c is None:
            return {"status": "UNKNOWN", "reason": "нет агрегата"}
        raise ValueError("STOP формат агрегата") from None
    except ValueError as exc:
        status, _, reason = str(exc).partition(" ")
        if status == "UNKNOWN":
            return {"status": "UNKNOWN", "reason": reason}
        raise

    q0, q10, has_tail = c["q0"], c["q10"], c["tail"]
    feed.require(c["g0"] >= q0 and c["g10"] >= q10, "положительность цен")
    n, total, cap = c["n"], c["ticks"], c["cap"]
    top = c["width"] - int(has_tail)
    bounds = _visible(n, total, cap, top)
    feed.require(bounds is not None, "нет допустимого видимого агрегата")
    lo, visible_hi = (q0 + q for q in bounds)
    outer_hi = c["q_hi"] if has_tail and visible_hi == q10 else visible_hi

    tick = _first_tail_tick(n, total) if has_tail else None
    possible = has_tail and tick <= cap
    refined_hi = c["q_hi"] if possible else visible_hi
    return {
        "status": "PASS",
        "visible_lo": lo,
        "visible_hi": visible_hi,
        "outer_hi": outer_hi,
        "full": feed.status(c, lo, outer_hi),
        "tail_possible": possible,
        "first_tail_tick_lower": tick,
        "refined_hi": refined_hi,
        "refined_full": feed.status(c, lo, refined_hi),
        "ten_prices": _ten_prices(c, top, refined_hi) if has_tail else None,
    }


def _count(rows):
    counts = Counter()
    for c, result in rows:
        counts["cases"] += 1
        counts["unknown_depth"] += c["tail"]
        counts["blocked_tail"] += c["tail"] and not result["tail_possible"]
        counts["possible_tail"] += result["tail_possible"]
        counts["strict_reduces_hi"] += result["refined_hi"] < result["outer_hi"]
        counts["strict_changes_full"] += result["refined_full"] != result["full"]
        ten = result["ten_prices"]
        supported = ten is not None and ten["status"] == "PASS"
        counts["ten_reduces_hi"] += bool(ten and ten.get("tightens_hi"))
        counts["ten_rejects_assumption"] += bool(ten and ten["status"] == "STOP")
        counts["ten_blocks_possible_tail"] += supported and result["tail_possible"] and not ten["tail_not_ruled_out"]
        counts["ten_raises_visible_lo"] += supported and ten["visible_lo"] > result["visible_lo"]
        counts["ten_reduces_visible_hi"] += supported and ten["visible_hi"] < result["visible_hi"]
        counts["ten_changes_full"] += supported and ten["refined_full"] != result["refined_full"]
    return dict(counts)


def _all_delays(rows):
    alternatives = defaultdict(dict)
    for c, result in rows:
        alternatives[c["signal_id"], c["shares"]][c["delay_ms"]] = (c, result)
    output = {kind: Counter() for kind in ("p0", "outer", "strict", "ten_prices")}
    for by_delay in alternatives.values():
        trio = [by_delay[delay] for delay in feed.DELAYS]
        ten = [
            result["ten_prices"]["refined_full"]
            if result["ten_prices"] and result["ten_prices"]["status"] == "PASS"
            else feed.UNKNOWN if result["ten_prices"] else result["refined_full"]
            for _, result in trio
        ]
        for kind, statuses in (
            ("p0", [feed.status(c, c["q0"], c["q0"]) for c, _ in trio]),
            ("outer", [result["full"] for _, result in trio]),
            ("strict", [result["refined_full"] for _, result in trio]),
            ("ten_prices", ten),
        ):
            output[kind][feed.all_delays(statuses)] += 1
    return {
        kind: {status: counts[status] for status in (feed.PASS, feed.FAIL, feed.UNKNOWN)}
        for kind, counts in output.items()
    }


def _example(c, result):
    return {
        "id": c["id"],
        "q0": c["q0"], "q10": c["q10"], "q_hi": c["q_hi"],
        "p0_cents": c["p0"], "p10_cents": c["p10"], "safe_cents": c["safe"],
        "n": c["n"], "ticks": c["ticks"], "cap": c["cap"],
        "visible_lo": result["visible_lo"], "visible_hi": result["visible_hi"],
        "outer_hi": result["outer_hi"], "refined_hi": result["refined_hi"],
        "first_tail_tick_lower": result["first_tail_tick_lower"],
        "ten_prices": result["ten_prices"],
    }


def _balanced(n, total):
    if not n:
        return {}
    tick, rest = divmod(total, n)
    return {tick: n - rest, tick + 1: rest} if rest else {tick: n}


def _tail_witness(c):
    n, total = c["n"], c["ticks"]
    levels = _balanced(n, total)
    condition = "ONE_AGGREGATE"

    # Для точных десяти цен закрепляем p0 и хотя бы по одной акции на расстояниях 1-9
    if c["q0"] and c["g0"] == c["q0"] * c["p0"] and c["cap"] >= 10 and (n > 9 or (n == 9 and total == 45)):
        extra = _balanced(n - 9, total - 45)
        if all(1 <= tick <= 9 for tick in extra):
            levels = {tick: 1 + extra.get(tick, 0) for tick in range(1, 10)}
            condition = "EXACT_TEN_PRICES"
    first = max(levels, default=0) + 1
    return {
        "condition": condition,
        "visible_increments": [[tick, qty] for tick, qty in levels.items()],
        "fills_at_safe": c["q_hi"],
        "fills_when_tail_outside_safe": c["q10"],
        "cheap_tail_price_cents": c["p0"] + c["d"] * first,
        "dear_tail_price_cents": c["safe"] + c["d"],
    }


def _examples(rows):
    examples = {}
    for c, result in rows:
        if result["refined_hi"] < result["outer_hi"]:
            examples.setdefault("strict_blocks_outer", _example(c, result))
        ten = result["ten_prices"]
        if ten and ten.get("tightens_hi"):
            examples.setdefault("ten_tightens", _example(c, result))
            if result["tail_possible"] and not ten["tail_not_ruled_out"]:
                examples.setdefault("ten_blocks_tail", _example(c, result))
        if result["tail_possible"] and c["q_hi"] == c["shares"] and "tail_changes_full" not in examples:
            example = _example(c, result)
            example["witness"] = _tail_witness(c)
            examples["tail_changes_full"] = example
    return examples


def study():
    """Подсчитать эффект по парам и по общему условию трех задержек"""
    rows = [(c, tail(c)) for c in feed.cases()]
    return {
        "cases": {c["id"]: result for c, result in rows},
        "summary": {
            "overall": _count(rows),
            "by_size": {str(q): _count([(c, r) for c, r in rows if c["shares"] == q]) for q in feed.SIZES},
            "by_delay": {str(d): _count([(c, r) for c, r in rows if c["delay_ms"] == d]) for d in feed.DELAYS},
            "all_delays": _all_delays(rows),
            "examples": _examples(rows),
        },
    }
