"""Отбор состава на сигнале и границы по наблюдаемым счетчикам R183"""

from collections import defaultdict
from decimal import Decimal, localcontext
from fractions import Fraction
from math import ceil, floor

from r183 import feed


INDEX = ("members", "core", "full", "candidates", "size")
STAGES = (*INDEX[:-1], "capacity", "size", "hm_slots", "active_slots")
TRANSITIONS = tuple(zip(STAGES, STAGES[1:]))
REASONS = {
    (True, True): "READY",
    (False, True): "J16_ONLY",
    (True, False): "B_ONLY",
    (False, False): "BOTH",
}


def _pct(numerator, denominator):
    if denominator == 0:
        return None
    with localcontext() as ctx:
        ctx.prec = 60
        return f"{Decimal(100 * numerator) / denominator:.6f}"


def _pct_bounds(bounds, denominator):
    if denominator == 0:
        return None
    low, high = (Fraction(10**8 * value, denominator) for value in bounds)
    return [f"{Decimal(x).scaleb(-6):.6f}" for x in (floor(low), ceil(high))]


def _overlap(universe, left, right):
    return [max(0, left + right - universe), min(left, right)]


def _entries(counts, entered_overlap, incomplete_overlap):
    members, candidates, size, entered, incomplete = (
        counts[k] for k in ("members", "candidates", "size", "entered", "incomplete")
    )
    return {
        "entered": entered,
        "incomplete": incomplete,
        "incomplete_of_entered_pct": _pct(incomplete, entered),
        "incomplete_of_members_pct": _pct(incomplete, members),
        "incomplete_per_j16_slot_pct": _pct(incomplete, size),
        "entered_candidates": entered_overlap,
        "incomplete_candidates": incomplete_overlap,
        "entered_of_candidates_pct": _pct_bounds(entered_overlap, candidates),
        "incomplete_of_candidates_pct": _pct_bounds(incomplete_overlap, candidates),
        "candidates_of_entered_pct": _pct_bounds(entered_overlap, entered),
        "undefined_denominators": [
            key for key in ("members", "candidates", "size", "entered") if counts[key] == 0
        ],
    }


def funnel(s):
    """Вернуть состояние текущего сигнала без сведений о дальнейшем исходе"""
    stages = {key: s[key] for key in INDEX}
    members, core, full, candidates, size = stages.values()
    entered, incomplete = s["entered"], s["incomplete_entries"]
    cap = min(16, candidates)
    feed.require(members >= core >= full >= candidates >= cap >= size >= 0, "Порядок отбора")
    feed.require(0 <= incomplete <= entered <= members, "Состав входящих")
    common, good = s["common"], s["good"]
    feed.require(0 <= common <= 60 and 0 <= good <= 60, "Предыстория")
    hm = size >= 8 and common >= 36
    training = good >= 36
    ready = hm and training
    feed.require((hm, ready) == (s["hm"], s["ready"]), "Условия допуска")
    feed.require(s["reason"] == REASONS[hm, training], "Причина допуска")
    counts = dict(stages, entered=entered, incomplete=incomplete)
    return {
        **stages,
        "capacity": cap,
        "hm_slots": size if hm else 0,
        "active_slots": size if ready else 0,
        "hm": hm,
        "ready": ready,
        "reason": s["reason"],
        "common": common,
        "good": good,
        "entries": _entries(
            counts, _overlap(members, entered, candidates), _overlap(members, incomplete, candidates)
        ),
    }


def _summary(rows):
    signals = [row["signal"] for row in rows]
    totals = {stage: sum(s[stage] for s in signals) for stage in STAGES}
    entries = [s["entries"] for s in signals]
    counts = {
        **totals,
        "entered": sum(e["entered"] for e in entries),
        "incomplete": sum(e["incomplete"] for e in entries),
    }
    return {
        "months": len(rows),
        "stages": totals,
        "losses": {
            f"{left}_to_{right}": {
                "count": totals[left] - totals[right],
                "denominator": totals[left],
                "pct": _pct(totals[left] - totals[right], totals[left]),
            }
            for left, right in TRANSITIONS
        },
        "hm": sum(s["hm"] for s in signals),
        "ready": sum(s["ready"] for s in signals),
        "by_reason": {r: sum(s["reason"] == r for s in signals) for r in REASONS.values()},
        "j16": {
            "empty": sum(s["size"] == 0 for s in signals),
            "small_nonempty": sum(0 < s["size"] < 8 for s in signals),
            "short_at_eight_or_more": sum(s["size"] >= 8 and s["common"] < 36 for s in signals),
            "empty_with_candidates": sum(s["size"] == 0 < s["candidates"] for s in signals),
            "below_eight_despite_capacity": sum(s["size"] < 8 <= s["capacity"] for s in signals),
            "below_capacity": sum(s["size"] < s["capacity"] for s in signals),
        },
        "entries": {
            **_entries(
                counts,
                [sum(e["entered_candidates"][i] for e in entries) for i in (0, 1)],
                [sum(e["incomplete_candidates"][i] for e in entries) for i in (0, 1)],
            ),
            "dates_with_entered": sum(e["entered"] > 0 for e in entries),
            "dates_with_incomplete": sum(e["incomplete"] > 0 for e in entries),
            "dates_with_guaranteed_entered_candidate": sum(
                e["entered_candidates"][0] > 0 for e in entries
            ),
            "dates_with_incomplete_above_j16": sum(
                s["entries"]["incomplete"] > s["size"] for s in signals
            ),
        },
        "after": {"exits": sum(row["after"]["exits"] for row in rows)},
    }


def _examples(signals):
    largest_losses = {}
    for left, right in TRANSITIONS:
        witness = max(signals, key=lambda s: s[left] - s[right])
        loss = witness[left] - witness[right]
        largest_losses[f"{left}_to_{right}"] = (
            {
                "day": witness["day"],
                "before": witness[left],
                "remaining": witness[right],
                "count": loss,
            }
            if loss
            else None
        )
    incomplete = max(
        (s for s in signals if s["entries"]["entered"] > 0),
        key=lambda s: Fraction(s["entries"]["incomplete"], s["entries"]["entered"]),
        default=None,
    )
    return {
        "largest_losses": largest_losses,
        "first_empty_with_candidates": next(
            (s for s in signals if s["size"] == 0 < s["candidates"]), None
        ),
        "training_only": [s for s in signals if s["reason"] == "B_ONLY"],
        "highest_incomplete_entry_share": incomplete,
    }


def study():
    rows = []
    years = defaultdict(list)
    for row in feed.cases():
        s, a = row["signal"], row["after"]
        record = {
            "signal": {"day": s["day"], **funnel(s)},
            "after": {"end": a["end"], "exits": a["exits"]},
        }
        rows.append(record)
        years[int(a["end"][:4])].append(record)
    return {
        "version": feed.VERSION,
        "rows": rows,
        "overall": _summary(rows),
        "years": [{"year": year, **_summary(group)} for year, group in years.items()],
        "examples": _examples([row["signal"] for row in rows]),
    }
