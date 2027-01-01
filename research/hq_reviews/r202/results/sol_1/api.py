"""Парная потеря защитной цены и контроля на одной отметке"""

from collections import Counter, defaultdict
from fractions import Fraction

from r202 import feed


ORDERS = ("WIN", "LOSS", "EQUAL", "WIN_OR_EQUAL", "LOSS_OR_EQUAL", "BOTH")
TASK_ORDERS = ("WIN", "LOSS", "EQUAL", "OTHER")


def _extremes(c, next_mid2):
    low = high = None
    for q in range(c["lo"], c["hi"] + 1):
        gross_lo, gross_hi = feed.sections(c, q)
        endpoints = (gross_lo,) if gross_lo == gross_hi else (gross_lo, gross_hi)
        for gross in endpoints:
            loss = feed.cost(c, q, gross, next_mid2)
            point = (loss, q, gross)
            if low is None or loss < low[0]:
                low = point
            if high is None or loss > high[0]:
                high = point
    return low, high


def _order(lo, hi):
    if hi < 0:
        return "WIN"
    if lo > 0:
        return "LOSS"
    if lo == hi == 0:
        return "EQUAL"
    if hi == 0:
        return "WIN_OR_EQUAL"
    if lo == 0:
        return "LOSS_OR_EQUAL"
    return "BOTH"


def compare(c, next_mid2):
    """Точная разность safe минус p0, с расчетом на весь заказ"""
    shares = c["shares"]
    d, mid2 = c["d"], c["mid2"]
    p0, safe = c["p0"], c["safe"]
    q0, g0 = c["q0"], c["g0"]
    lo_fill, visible_hi, hi_fill = c["lo"], c["visible_hi"], c["hi"]
    feed.require(
        all(type(q) is int for q in (q0, lo_fill, visible_hi, hi_fill, shares))
        and 0 <= q0 <= lo_fill <= visible_hi <= hi_fill <= shares and shares > 0,
        "порядок количеств",
    )
    feed.require(
        type(d) is int and d in (-1, 1) and all(type(p) is int and p > 0 for p in (mid2, p0, safe))
        and c["cap"] == d * (safe - p0) >= 0,
        "сигнал",
    )
    feed.require(type(g0) is int and g0 >= 0 and (q0 == 0) == (g0 == 0), "сумма контроля")
    known = {
        "base_q": q0, "base_gross": g0, "safe_q_lo": lo_fill, "safe_q_hi": hi_fill,
        "safe_amount_lo_micros": c.get("amount_lo_micros"),
        "safe_amount_hi_micros": c.get("amount_hi_micros"),
    }
    if next_mid2 is None:
        return dict(
            known, panel="NO_MARK", base_bp=None, base_cents=None, base_status=None,
            safe_lo_bp=None, safe_hi_bp=None, status=None,
            delta_lo_bp=None, delta_hi_bp=None, delta_lo_cents=None, delta_hi_cents=None,
            order=None, min_at=None, max_at=None,
        )

    feed.require(type(next_mid2) is int and next_mid2 > 0, "последующая отметка")
    base = feed.cost(c, q0, g0, next_mid2)
    low, high = _extremes(c, next_mid2)
    lo, hi = low[0], high[0]
    base_bp, lo_bp, hi_bp = (feed.bp(c, loss) for loss in (base, lo, hi))
    delta_lo, delta_hi = lo - base, hi - base
    return dict(
        known, panel="PAIRED", base_bp=str(base_bp), base_cents=str(base),
        base_status=feed.status(base_bp, base_bp),
        safe_lo_bp=str(lo_bp), safe_hi_bp=str(hi_bp), status=feed.status(lo_bp, hi_bp),
        delta_lo_bp=str(lo_bp - base_bp), delta_hi_bp=str(hi_bp - base_bp),
        delta_lo_cents=str(delta_lo), delta_hi_cents=str(delta_hi), order=_order(delta_lo, delta_hi),
        min_at={"q": low[1], "gross": low[2]}, max_at={"q": high[1], "gross": high[2]},
    )


def _components(c, q, gross, next_mid2):
    d, mid2 = c["d"], c["mid2"]
    remainder = c["shares"] - q
    values = {
        "price_cents": Fraction(d * (2 * gross - q * mid2), 2),
        "fee_cents": Fraction(feed.FEE * gross, feed.DEN),
        "opportunity_cents": Fraction(d * remainder * (next_mid2 - mid2), 2),
    }
    total = feed.cost(c, q, gross, next_mid2)
    feed.require(sum(values.values()) == total, "разложение потери")
    return dict(
        q=q, remainder=remainder, gross=gross,
        **{field: str(value) for field, value in values.items()},
        total_cents=str(total), total_bp=str(feed.bp(c, total)),
    )


def _example(c, next_mid2, result):
    return dict(
        id=c["id"], shares=c["shares"], side=c["side"], delay_ms=c["delay_ms"],
        mid2=c["mid2"], next_mid2=next_mid2, p0=c["p0"], safe=c["safe"],
        base=_components(c, c["q0"], c["g0"], next_mid2),
        low=_components(c, **result["min_at"], next_mid2=next_mid2),
        high=_components(c, **result["max_at"], next_mid2=next_mid2),
    )


def _slices(rows):
    orders = Counter(row["order"] for row in rows)
    transitions = Counter(f"{row['base_status']}->{row['status']}" for row in rows)
    return dict(
        n=len(rows), order={k: orders[k] for k in ORDERS},
        budget_transitions={
            f"{base}->{safe}": transitions[f"{base}->{safe}"]
            for base in (feed.PASS, feed.FAIL)
            for safe in (feed.PASS, feed.FAIL, feed.UNKNOWN)
        },
    )


def _tasks(rows):
    counts = Counter(row["order"] for row in rows)
    return dict(n=len(rows), order={k: counts[k] for k in TASK_ORDERS})


def _by(rows, field, summarize):
    groups = defaultdict(list)
    for row in rows:
        groups[row[field]].append(row)
    return {str(key): summarize(values) for key, values in sorted(groups.items())}


def _all_delays(rows):
    feed.require(set(rows) == set(feed.DELAYS), "набор задержек")
    values = [rows[delay] for delay in feed.DELAYS]
    panels = {row["panel"] for row in values}
    feed.require(len(panels) == 1, "отметки задачи")
    if panels == {"NO_MARK"}:
        return None
    orders = {row["order"] for row in values}
    if orders in ({"WIN"}, {"LOSS"}, {"EQUAL"}):
        return next(iter(orders))
    return "OTHER"


def study():
    """Панель одной сессии, отдельный учет срезов без получасовой отметки"""
    rows = list(feed.cases())
    marks = feed.marks()
    feed.require(set(marks) == {c["signal_id"] for c in rows}, "ключи оценок")

    cases, paired, examples = {}, [], {}
    by_task = defaultdict(dict)
    for c in rows:
        delay, signal = c["delay_ms"], c["signal_id"]
        feed.require(
            c["shares"] in feed.SIZES and delay in feed.DELAYS
            and c["arrival_ns"] == c["signal_ns"] + delay * 10**6
            and c["d"] == {"BUY": 1, "SELL": -1}.get(c["side"]),
            "срез прихода",
        )
        next_mid2 = marks[signal]
        result = compare(c, next_mid2)
        cases[c["id"]] = result
        group = by_task[signal, c["side"], c["shares"]]
        feed.require(delay not in group, "повтор задержки")
        group[delay] = result
        if result["panel"] == "PAIRED":
            paired.append(dict(result, shares=c["shares"], delay_ms=delay, side=c["side"]))
            transition = f"{result['base_status']}->{result['status']}"
            keys = [transition] if transition in ("FAIL->PASS", "PASS->FAIL") else []
            if result["order"] == "BOTH":
                keys.append("BOTH")
            for key in keys:
                if key not in examples or c["id"] < examples[key]["id"]:
                    examples[key] = _example(c, next_mid2, result)

    tasks = []
    for (_, side, shares), group in by_task.items():
        order = _all_delays(group)
        if order is not None:
            tasks.append(dict(side=side, shares=shares, order=order))

    return {
        "cases": cases,
        "summary": {
            "no_mark": {"slices": len(cases) - len(paired), "tasks": len(by_task) - len(tasks)},
            "paired": {
                "overall": _slices(paired),
                "by_shares": _by(paired, "shares", _slices),
                "by_delay_ms": _by(paired, "delay_ms", _slices),
                "by_side": _by(paired, "side", _slices),
            },
            "all_delays": {
                "overall": _tasks(tasks),
                "by_shares": _by(tasks, "shares", _tasks),
                "by_side": _by(tasks, "side", _tasks),
            },
            "examples": examples,
        },
    }
