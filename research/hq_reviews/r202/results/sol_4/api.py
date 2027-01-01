"""Полная потеря по защитной цене при разных границах глубины и задержках"""

from collections import Counter, defaultdict
from fractions import Fraction

from r202 import feed


ORDERS = ("WORSE", "BETTER", "EQUAL", "UNDETERMINED")
STATUSES = (feed.PASS, feed.FAIL, feed.UNKNOWN)


def _at_quantity(c, q, gross, next_mid2):
    low, high = gross if c["d"] == 1 else gross[::-1]
    return (feed.cost(c, q, low, next_mid2), q, low), (feed.cost(c, q, high, next_mid2), q, high)


def _interval(c, points):
    lower, upper = points
    bounds = [feed.bp(c, point[0]) for point in points]
    return {
        "lo_bp": str(bounds[0]),
        "hi_bp": str(bounds[1]),
        "status": feed.status(*bounds),
        "witness": [list(lower[1:]), list(upper[1:])],
    }


def depth(c, next_mid2):
    """Два точных интервала потери в модели сечений для одного прихода"""
    try:
        n, q0, lo, visible_hi, hi, mid2 = (c[k] for k in ("shares", "q0", "lo", "visible_hi", "hi", "mid2"))
        amount_lo, amount_hi = c["amount_lo_micros"], c["amount_hi_micros"]
        side, tail_possible = c["d"], c["tail_possible"]
    except KeyError:
        raise ValueError("UNKNOWN нет поля агрегата") from None
    feed.require(
        all(type(x) is int for x in (n, q0, lo, visible_hi, hi, mid2, amount_lo, amount_hi, side))
        and 0 <= q0 <= lo <= visible_hi <= hi <= n
        and mid2 > 0 and n > 0 and 0 <= amount_lo <= amount_hi
        and side in (-1, 1) and type(tail_possible) is bool,
        "агрегат",
    )
    feed.require(next_mid2 is None or type(next_mid2) is int and next_mid2 > 0, "отметка")

    base = {
        "panel": "NO_MARK" if next_mid2 is None else "PAIRED",
        "q0": q0, "lo": lo, "visible_hi": visible_hi, "hi": hi,
        "tail_possible": tail_possible,
        "amount_lo_micros": amount_lo, "amount_hi_micros": amount_hi,
    }
    if next_mid2 is None:
        return base | dict.fromkeys((
            "visible_lo_bp", "visible_hi_bp", "visible_status", "visible_witness",
            "lo_bp", "hi_bp", "status", "witness",
        ))

    lower = upper = None
    for q in range(lo, visible_hi + 1):
        gross = feed.sections(c, q)
        low, high = _at_quantity(c, q, gross, next_mid2)
        lower = min(lower, low) if lower is not None else low
        upper = max(upper, high) if upper is not None else high

    visible = _interval(c, (lower, upper))
    if hi > visible_hi:
        feed.require(
            tail_possible and visible_hi == c["q10"] and gross == (c["g10"], c["g10"]),
            "стык хвоста",
        )
        # После q10 оба края потери линейны по q, а точка q10 уже учтена
        low, high = _at_quantity(c, hi, feed.sections(c, hi), next_mid2)
        lower, upper = min(lower, low), max(upper, high)
    return base | {f"visible_{k}": value for k, value in visible.items()} | _interval(c, (lower, upper))


def _presence(rows):
    known = [r for r in rows if r["panel"] == "PAIRED"]
    visible, full = (Counter(r[field] for r in known) for field in ("visible_status", "status"))
    return {
        "paired": len(known),
        "no_mark": len(rows) - len(known),
        "visible": {status: visible[status] for status in STATUSES},
        "with_tail": {status: full[status] for status in STATUSES},
        "wider_interval": sum(
            r["visible_lo_bp"] != r["lo_bp"] or r["visible_hi_bp"] != r["hi_bp"]
            for r in known
        ),
        "to_unknown": {
            status: sum(r["visible_status"] == status and r["status"] == feed.UNKNOWN for r in known)
            for status in (feed.PASS, feed.FAIL)
        },
    }


def _delay_difference(early, late, prefix):
    lo, hi = (
        Fraction(late[prefix + "lo_bp"]) - Fraction(early[prefix + "hi_bp"]),
        Fraction(late[prefix + "hi_bp"]) - Fraction(early[prefix + "lo_bp"]),
    )
    if lo > 0:
        order = "WORSE"
    elif hi < 0:
        order = "BETTER"
    else:
        order = "EQUAL" if lo == hi == 0 else "UNDETERMINED"
    return {"order": order, "lo_bp": str(lo), "hi_bp": str(hi)}


def _delay_counts(rows):
    visible, full = (Counter(r[k]["order"] for r in rows) for k in ("visible", "with_tail"))
    return {
        "paired": len(rows),
        "visible": {order: visible[order] for order in ORDERS},
        "with_tail": {order: full[order] for order in ORDERS},
        "wider_difference": sum(r["visible"] != r["with_tail"] for r in rows),
        "strict_order_lost": sum(
            r["visible"]["order"] in ("WORSE", "BETTER") and r["with_tail"]["order"] == "UNDETERMINED"
            for r in rows
        ),
    }


def _record(c, r, mark):
    q, gross = r["witness"][0]
    movement = feed.bp(c, Fraction(c["d"] * (c["shares"] - q) * (mark - c["mid2"]), 2))
    return {
        "id": c["id"], "shares": c["shares"], "delay_ms": c["delay_ms"],
        "mid2": c["mid2"], "next_mid2": mark, "safe_cents": c["safe"],
        "q": q, "gross_cents": gross,
        "executed_bp": str(Fraction(r["lo_bp"]) - movement),
        "unfilled_bp": str(movement),
        "loss_bp": r["lo_bp"],
    }


def _delay_study(rows, marks):
    groups = defaultdict(dict)
    for c, result in rows:
        groups[c["signal_id"], c["shares"]][c["delay_ms"]] = (c, result)

    pairs = {str(delay): {} for delay in feed.DELAYS if delay != 0}
    examples = {}
    no_mark_tasks = 0
    for (signal, shares), by_delay in groups.items():
        feed.require(set(by_delay) == set(feed.DELAYS), "набор задержек")
        c0, r0 = by_delay[0]
        if marks[signal] is None:
            no_mark_tasks += 1
            continue
        for delay, output in pairs.items():
            c1, r1 = by_delay[int(delay)]
            feed.require(
                all(c0[k] == c1[k] for k in ("mid2", "d", "p0", "safe")),
                "сигнал в паре",
            )
            pair = {
                "shares": shares,
                "visible": _delay_difference(r0, r1, "visible_"),
                "with_tail": _delay_difference(r0, r1, ""),
            }
            output[f"{signal}-{shares}"] = pair
            order = pair["with_tail"]["order"]
            if (
                order in ("WORSE", "BETTER") and order not in examples
                and r0["lo"] == r0["hi"] and r1["lo"] == r1["hi"] and r0["lo"] != r1["lo"]
                and r0["lo_bp"] == r0["hi_bp"] and r1["lo_bp"] == r1["hi_bp"]
            ):
                examples[order] = {
                    "early": _record(c0, r0, marks[signal]),
                    "late": _record(c1, r1, marks[signal]),
                    "delta_bp": pair["with_tail"]["lo_bp"],
                }
    totals = {
        delay: _delay_counts(list(output.values())) | {
            "no_mark_tasks": no_mark_tasks,
            "by_size": {
                str(n): _delay_counts([r for r in output.values() if r["shares"] == n])
                for n in feed.SIZES
            },
        }
        for delay, output in pairs.items()
    }
    return pairs, totals, examples


def _depth_examples(rows):
    examples = {}
    for c, r in rows:
        if r["panel"] != "PAIRED" or r["status"] != feed.UNKNOWN:
            continue
        before = r["visible_status"]
        if before in (feed.PASS, feed.FAIL) and before not in examples:
            examples[before] = {
                "id": c["id"], "safe_cents": c["safe"],
                "visible_hi": r["visible_hi"], "hi": r["hi"],
                "visible_bp": [r["visible_lo_bp"], r["visible_hi_bp"]],
                "with_tail_bp": [r["lo_bp"], r["hi_bp"]],
                "visible_witness": r["visible_witness"], "witness": r["witness"],
            }
    return examples


def study():
    """Вычислить интервалы в разрешенных строках и сопоставить задержки с нулевой"""
    marks = feed.marks()
    rows = [(c, depth(c, marks[c["signal_id"]])) for c in feed.cases()]
    pairs, totals, delay_examples = _delay_study(rows, marks)
    return {
        "cases": {c["id"]: result for c, result in rows},
        "delay_pairs": pairs,
        "summary": {
            "overall": _presence([result for _, result in rows]),
            "by_size": {
                str(n): _presence([r for c, r in rows if c["shares"] == n]) for n in feed.SIZES
            },
            "by_delay": {
                str(d): _presence([r for c, r in rows if c["delay_ms"] == d]) for d in feed.DELAYS
            },
            "delay_vs_zero": totals,
            "depth_examples": _depth_examples(rows),
            "delay_examples": delay_examples,
        },
    }
