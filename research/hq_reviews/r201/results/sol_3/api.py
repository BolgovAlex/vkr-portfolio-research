"""Денежные границы исполнения на сохраненных агрегатах Nasdaq"""

from collections import Counter
from fractions import Fraction

from r201 import feed


def _counts(n, ticks, cap, edge):
    if cap == 0:
        return 0, 0
    if cap >= edge:
        return n, n
    lower = max(0, (n * (cap + 1) - ticks + cap - 1) // cap)
    upper = min(n, (n * edge - ticks) // (edge - cap))
    return lower, upper


def _accepted_ticks(n, ticks, cap, edge, count):
    rejected = n - count
    return max(count, ticks - rejected * edge), min(count * cap, ticks - rejected * (cap + 1))


def _blocks(count, ticks):
    """Два соседних расстояния дают любую допустимую целую сумму"""
    if count == 0:
        return []
    distance, rest = divmod(ticks, count)
    blocks = [[distance, count - rest]]
    if rest:
        blocks.append([distance + 1, rest])
    return blocks


def _gross(c, count, ticks):
    return c["g0"] + count * c["p0"] + c["d"] * ticks


def _usd(gross, rate):
    return str(Fraction(gross * rate, feed.CENTS * feed.DEN))


def _cash(c, gross_lo, gross_hi):
    if c["d"] == 1:
        rate = feed.DEN + feed.FEE
        reserved = c["shares"] * c["safe"]
        return {
            "reserve_usd": _usd(reserved, rate),
            "debit_lo_usd": _usd(gross_lo, rate),
            "debit_hi_usd": _usd(gross_hi, rate),
            "release_lo_usd": _usd(reserved - gross_hi, rate),
            "release_hi_usd": _usd(reserved - gross_lo, rate),
        }
    rate = feed.DEN - feed.FEE
    return {
        "receivable_lo_usd": _usd(gross_lo, rate),
        "receivable_hi_usd": _usd(gross_hi, rate),
        "cash_increase_before_credit_usd": "0",
    }


def _witness(c, count, accepted):
    return _blocks(count, accepted) + _blocks(c["n"] - count, c["ticks"] - accepted)


def money(c):
    """Точные видимые границы и отдельная денежная оценка неизвестной глубины"""
    try:
        feed.require(c is not None, "нет агрегата", feed.UNKNOWN)
        feed.require(type(c) is dict, "формат агрегата")
        feed.validate(c)
        feed.require(c["g0"] >= c["q0"], "положительные цены")
    except KeyError:
        return {"status": feed.UNKNOWN, "reason": "неполный агрегат"}
    except ValueError as exc:
        status, _, reason = str(exc).partition(" ")
        if status != feed.UNKNOWN:
            raise
        return {"status": status, "reason": reason}

    n, ticks, cap = c["n"], c["ticks"], c["cap"]
    edge = c["width"] - int(c["tail"])
    k_lo, k_hi = _counts(n, ticks, cap, edge)
    lo_ticks = _accepted_ticks(n, ticks, cap, edge, k_lo)
    hi_ticks = _accepted_ticks(n, ticks, cap, edge, k_hi)
    accepted_lo = lo_ticks[0] if c["d"] == 1 else lo_ticks[1]
    accepted_hi = hi_ticks[1] if c["d"] == 1 else hi_ticks[0]
    gross_lo = _gross(c, k_lo, accepted_lo)
    gross_hi = _gross(c, k_hi, accepted_hi)
    visible_lo, visible_hi = c["q0"] + k_lo, c["q0"] + k_hi
    hi = c["q_hi"] if c["tail"] and visible_hi == c["q10"] else visible_hi

    tail = None
    if c["tail"]:
        additional = hi - visible_hi
        unit_ceiling = c["safe"] if c["d"] == 1 else c["p0"]
        extra_ceiling = additional * unit_ceiling
        all_hi = gross_hi + extra_ceiling
        tail = {
            "status": feed.UNKNOWN if additional else feed.PASS,
            "additional_hi": additional,
            "extra_gross_hi": extra_ceiling,
            "gross_all_lo": gross_lo,
            "gross_all_hi": all_hi,
            "fee_all_hi_usd": _usd(all_hi, feed.FEE),
            "cash_all": _cash(c, gross_lo, all_hi),
        }
    low_witness = _witness(c, k_lo, accepted_lo)
    high_witness = _witness(c, k_hi, accepted_hi)
    witnesses = [low_witness] if low_witness == high_witness else [low_witness, high_witness]
    return {
        "status": feed.PASS,
        "visible_lo": visible_lo,
        "visible_hi": visible_hi,
        "lo": visible_lo,
        "hi": hi,
        "full": feed.status(c, visible_lo, hi),
        "gross_lo": gross_lo,
        "gross_hi": gross_hi,
        "fee_lo_usd": _usd(gross_lo, feed.FEE),
        "fee_hi_usd": _usd(gross_hi, feed.FEE),
        "cash": _cash(c, gross_lo, gross_hi),
        "witnesses": witnesses,
        "tail": tail,
    }


def _count(rows):
    known = [r for r in rows if r["status"] == feed.PASS]
    fixed_visible = [r for r in known if r["visible_lo"] == r["visible_hi"]]
    fixed_total = [r for r in known if r["lo"] == r["hi"]]
    return {
        "cases": len(rows),
        "unknown": len(rows) - len(known),
        "fixed_visible_qty": len(fixed_visible),
        "fixed_visible_qty_variable_gross": sum(r["gross_lo"] < r["gross_hi"] for r in fixed_visible),
        "fixed_total_qty": len(fixed_total),
        "fixed_total_qty_variable_gross": sum(r["gross_lo"] < r["gross_hi"] for r in fixed_total),
        "variable_visible_gross": sum(r["gross_lo"] < r["gross_hi"] for r in known),
        "tail_flagged": sum(r["tail"] is not None for r in known),
        "tail_may_add_qty": sum(r["hi"] > r["visible_hi"] for r in known),
        "full": dict(Counter(r["full"] for r in known)),
    }


def study():
    cases = {}
    groups = {name: {} for name in ("shares", "delay_ms", "side")}
    delays = {}
    fixed_visible = Counter()
    for c in feed.cases():
        result = money(c)
        cases[c["id"]] = result
        if result["status"] == feed.PASS and result["visible_lo"] == result["visible_hi"]:
            count = result["visible_lo"]
            if c["q0"] == c["q10"]:
                fixed_visible["no_increment"] += 1
            elif count == c["q0"]:
                fixed_visible["only_q0"] += 1
            elif count == c["q10"]:
                fixed_visible["all_visible"] += 1
            else:
                fixed_visible["interior"] += 1
        for name, group in groups.items():
            group.setdefault(str(c[name]), []).append(result)
        key = c["signal_id"], c["shares"]
        delays.setdefault(key, {})[c["delay_ms"]] = result.get("full", feed.UNKNOWN)

    combined = []
    for expected in delays.values():
        feed.require(set(expected) == set(feed.DELAYS), "границы задержек")
        combined.append(feed.all_delays([expected[delay] for delay in feed.DELAYS]))
    example = min(
        (
            key for key, row in cases.items()
            if row["status"] == feed.PASS and row["lo"] == row["hi"] and row["gross_lo"] < row["gross_hi"]
        ),
        default=None,
    )
    summary = {
        "overall": _count(cases.values()),
        "by_shares": {key: _count(rows) for key, rows in groups["shares"].items()},
        "by_delay_ms": {key: _count(rows) for key, rows in groups["delay_ms"].items()},
        "by_side": {key: _count(rows) for key, rows in groups["side"].items()},
        "full_all_delays": dict(Counter(combined)),
        "fixed_visible_qty_breakdown": dict(fixed_visible),
        "fixed_qty_variable_gross_example": example,
    }
    return {"cases": cases, "summary": summary}
