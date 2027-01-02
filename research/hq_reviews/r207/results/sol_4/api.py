"""Взвешенный недобор и сравнение задержек по сохраненным снимкам R207"""

from collections import Counter
from fractions import Fraction
from pathlib import Path
import sys

reviews = str(Path(__file__).resolve().parents[3])
if reviews not in sys.path:
    sys.path.insert(0, reviews)

from r207 import feed


DELAY_KEYS = tuple(map(str, feed.DELAYS))
PRIMARY = ("Q2000", "USD100000")
STATUSES = (feed.PASS, feed.FAIL, feed.UNKNOWN)
PLAN_FIELDS = ("signal_id", "symbol", "side", "d", "signal_ns", "mid2", "p0", "safe")


def _amounts(n, mid2, lo, hi, visible_hi, base):
    return {
        "lo": lo, "hi": hi, "visible_hi": visible_hi, "base": base,
        "status": feed.order_status(n, lo, hi),
        "visible_status": feed.order_status(n, lo, visible_hi),
        "base_status": feed.order_status(n, base, base),
        "short_lo2": (n - hi) * mid2,
        "short_hi2": (n - lo) * mid2,
        "visible_short_lo2": (n - visible_hi) * mid2,
        "base_short2": (n - base) * mid2,
        "tail_gain2": (hi - visible_hi) * mid2,
        "width2": (hi - lo) * mid2,
    }


def _delay_effect(mid2, first, later, worst):
    late_lo = min(row["lo"] for row in later)
    late_hi = min(row["hi"] for row in later)
    return {
        "extra_lo2": max(0, first["lo"] - late_hi) * mid2,
        "extra_hi2": max(0, first["hi"] - late_lo) * mid2,
        "base_extra2": (first["base"] - worst["base"]) * mid2,
        "width_zero2": first["width2"],
        "width_worst2": worst["width2"],
    }


def depth(c):
    """Префикс N на каждом приходе и интервальная оценка худшей задержки"""
    try:
        n, mid2, nominal2 = (c[k] for k in ("shares", "mid2", "nominal2"))
        plan = {key: c[key] for key in PLAN_FIELDS}
        arrivals = c["arrivals"]
        feed.combine(plan, arrivals)
        feed.require(
            type(n) is int and 0 < n <= feed.LIMIT
            and type(mid2) is int and mid2 > 0 and type(nominal2) is int and nominal2 == n * mid2,
            "номинал или размер",
        )
        p0, safe, d = (plan[k] for k in ("p0", "safe", "d"))
        feed.require(
            type(p0) is int and type(safe) is int and min(p0, safe) > 0
            and type(d) is int and d == {"BUY": 1, "SELL": -1}.get(plan["side"])
            and d * (safe - p0) >= 0
            and 10_000 * d * (2 * safe - mid2) + 2 * feed.FEE * safe <= feed.BUDGET * mid2,
            "ценовой предел",
        )
        delays = {}
        for r in arrivals:
            feed.require(all(type(r[key]) is int for key in ("q0", "lo", "visible_hi", "hi")), "количество")
            q = feed.quantity(n, r)
            delays[str(r["delay_ms"])] = _amounts(n, mid2, q["lo"], q["hi"], q["visible_hi"], q["q0"])
    except KeyError:
        raise ValueError("UNKNOWN нет поля снимка или плана") from None

    fields = ("lo", "hi", "visible_hi", "base")
    minima = [min(row[k] for row in delays.values()) for k in fields]
    worst = _amounts(n, mid2, *minima)
    return {
        "shares": n, "mid2": mid2, "nominal2": nominal2, "p0": p0, "safe": safe,
        **worst, "delays": delays,
        "binding_delays": {
            k: [int(delay) for delay, row in delays.items() if row[k] == worst[k]] for k in fields
        },
        "delay_effect": _delay_effect(mid2, delays["0"], [delays[k] for k in DELAY_KEYS[1:]], worst),
    }


def _share(amount, denom):
    return str(Fraction(amount, denom)) if denom else None


def _counts(views, field):
    counts = Counter(row[field] for row in views)
    return {key: counts[key] for key in STATUSES}


def _summarize(rows, delay):
    views = [r if delay is None else r["delays"][delay] for r in rows]
    denom = sum(r["nominal2"] for r in rows)
    stats = {
        key: sum(row[key] for row in views)
        for key in ("short_lo2", "short_hi2", "visible_short_lo2", "base_short2", "tail_gain2", "width2")
    }
    out = {
        "count": len(rows),
        "nominal2": denom,
        **stats,
        "short_share_lo": _share(stats["short_lo2"], denom),
        "short_share_hi": _share(stats["short_hi2"], denom),
        "visible_short_share_lo": _share(stats["visible_short_lo2"], denom),
        "base_short_share": _share(stats["base_short2"], denom),
        "tail_gain_share": _share(stats["tail_gain2"], denom),
        "status_counts": _counts(views, "status"),
        "visible_counts": _counts(views, "visible_status"),
        "base_counts": _counts(views, "base_status"),
        "tail_extends": sum(row["tail_gain2"] > 0 for row in views),
        "tail_to_possible_full": sum(
            row["visible_status"] == feed.FAIL and row["status"] == feed.UNKNOWN for row in views
        ),
        "certain_zero": sum(row["hi"] == 0 for row in views),
    }
    if delay is None:
        effect = [r["delay_effect"] for r in rows]
        lo = sum(r["extra_lo2"] for r in effect)
        hi = sum(r["extra_hi2"] for r in effect)
        out["delay_effect"] = {
            "extra_lo2": lo, "extra_hi2": hi,
            "extra_share_lo": _share(lo, denom), "extra_share_hi": _share(hi, denom),
            "base_extra2": sum(row["base_extra2"] for row in effect),
            "width_zero2": sum(row["width_zero2"] for row in effect),
            "width_worst2": sum(row["width_worst2"] for row in effect),
            "strictly_worse": sum(row["extra_lo2"] > 0 for row in effect),
            "possibly_worse": sum(row["extra_hi2"] > 0 for row in effect),
        }
    return out


def _leader(bounds):
    if any(value is None for value in bounds.values()):
        return {"status": feed.UNKNOWN, "margin_lo": None, "margin_hi": None}
    lo, hi = bounds["AMZN"]
    rivals = [bounds[key] for key in feed.SYMBOLS if key != "AMZN"]
    better_than_all = lo - max(high for _, high in rivals)
    could_be_better = hi - max(low for low, _ in rivals)
    status = feed.PASS if better_than_all > 0 else feed.FAIL if could_be_better <= 0 else feed.UNKNOWN
    return {"status": status, "margin_lo": str(better_than_all), "margin_hi": str(could_be_better)}


def _bounds(summary):
    return {
        symbol: (Fraction(r["short_lo2"], r["nominal2"]), Fraction(r["short_hi2"], r["nominal2"]))
        if r["nominal2"] else None
        for symbol, r in summary.items()
    }


def _panel(rows, delay=None):
    symbols = {
        symbol: _summarize([row for row in rows if row["symbol"] == symbol], delay)
        for symbol in feed.SYMBOLS
    }
    base = {
        symbol: (Fraction(r["base_short2"], r["nominal2"]),) * 2 if r["nominal2"] else None
        for symbol, r in symbols.items()
    }
    return {"symbols": symbols, "safe_leader": _leader(_bounds(symbols)), "base_leader": _leader(base)}


def _largest_snapshot(rows, delay, field):
    if not rows:
        return None
    key, row = max(rows.items(), key=lambda item: (item[1]["delays"][delay][field], item[0]))
    view = row["delays"][delay]
    if view[field] == 0:
        return None
    return {
        "id": key, "delay_ms": int(delay), "shares": row["shares"],
        **{k: view[k] for k in ("lo", "hi", "visible_hi", "tail_gain2", "width2")},
    }


def _influence(rows, symbols):
    """Сдвиг критерия от удаления одного снимка с сохранением того же сигнала"""
    before_bounds = _bounds(symbols)
    before = _leader(before_bounds)
    if before["margin_lo"] is None:
        return {}
    result = {}
    largest = dict.fromkeys(("margin_lo", "margin_hi"), Fraction(0))
    for key, row in rows.items():
        name, n, mid2 = (row[k] for k in ("symbol", "shares", "mid2"))
        current = symbols[name]
        denom = current["nominal2"]
        for delay in DELAY_KEYS:
            kept = [v for k, v in row["delays"].items() if k != delay]
            changed_lo2 = (n - min(v["hi"] for v in kept)) * mid2
            changed_hi2 = (n - min(v["lo"] for v in kept)) * mid2
            changed = (
                Fraction(current["short_lo2"] - row["short_lo2"] + changed_lo2, denom),
                Fraction(current["short_hi2"] - row["short_hi2"] + changed_hi2, denom),
            )
            after = _leader(before_bounds | {name: changed})
            for margin in largest:
                shift = Fraction(after[margin]) - Fraction(before[margin])
                if abs(shift) > largest[margin]:
                    largest[margin] = abs(shift)
                    result[margin] = {
                        "id": key, "delay_ms": int(delay), "delta": str(shift),
                        "status_before": before["status"], "status_after": after["status"],
                        "short_before2": [row["short_lo2"], row["short_hi2"]],
                        "short_after2": [changed_lo2, changed_hi2],
                    }
    return result


def study():
    """Проверить заранее заданный критерий без чтения получасовых отметок"""
    cases = {}
    for c in feed.cases():
        cases[c["id"]] = {key: c[key] for key in ("symbol", "side", "mode", "signal_ns")} | depth(c)

    by_mode = {}
    for mode in feed.MODES:
        group = {key: r for key, r in cases.items() if r["mode"] == mode}
        rows = list(group.values())
        worst = _panel(rows)
        by_mode[mode] = {
            "worst": worst,
            "by_side": {side: _panel([r for r in rows if r["side"] == side]) for side in ("BUY", "SELL")},
            "by_delay": {
                delay: _panel(rows, delay) | {
                    "largest_tail": _largest_snapshot(group, delay, "tail_gain2"),
                    "largest_width": _largest_snapshot(group, delay, "width2"),
                    "worst_lo_ties": sum(int(delay) in r["binding_delays"]["lo"] for r in rows),
                    "worst_hi_ties": sum(int(delay) in r["binding_delays"]["hi"] for r in rows),
                }
                for delay in DELAY_KEYS
            },
        }
        if mode in PRIMARY:
            by_mode[mode]["most_influential_snapshot"] = _influence(group, worst["symbols"])

    statuses = {mode: by_mode[mode]["worst"]["safe_leader"]["status"] for mode in PRIMARY}
    lead = feed.FAIL if feed.FAIL in statuses.values() else feed.PASS if all(
        v == feed.PASS for v in statuses.values()
    ) else feed.UNKNOWN
    return {"cases": cases, "summary": {"hypothesis": {"status": lead, "modes": statuses}, "by_mode": by_mode}}
