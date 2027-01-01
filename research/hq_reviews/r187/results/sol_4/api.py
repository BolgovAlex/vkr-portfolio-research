"""Размеры полной заявки в бюджете на трех сохраненных задержках"""

from collections import Counter, defaultdict
from fractions import Fraction
from itertools import combinations
from math import comb

from r187 import feed


PASS, FAIL, UNKNOWN = feed.PASS, feed.FAIL, feed.UNKNOWN
STATUSES = (PASS, FAIL, UNKNOWN)
BLOCKERS = ("pass", "unknown", "quantity_only", "price_only", "quantity_and_price")


def _fixed(g):
    if not isinstance(g, list) or len(g) != len(feed.SIZES):
        raise ValueError("STOP")
    try:
        signal = g[0]["signal"]
        if not signal["signal_id"] or signal["side"] not in ("BUY", "SELL"):
            raise ValueError("STOP")
        tasks = {t["shares"]: t for t in g}
        if set(tasks) != set(feed.SIZES) or any(t["signal"] != signal for t in g):
            raise ValueError("STOP")

        signal_key = feed.key(signal)
        for size, task in tasks.items():
            orders = task["orders"]
            if set(orders) != set(feed.OFFSETS):
                raise ValueError("STOP")
            for offset, cases in orders.items():
                if (
                    tuple(r["delay_ms"] for r in cases) != feed.DELAYS
                    or len({r["order_id"] for r in cases}) != 1
                    or any(
                        feed.key(r) != signal_key
                        or r["shares"] != size
                        or r["offset_bp"] != offset
                        or r["arrival_ns"] != r["signal_ns"] + 1_000_000 * r["delay_ms"]
                        for r in cases
                    )
                ):
                    raise ValueError("STOP")

        return signal["signal_id"], tasks, {size: feed.fixed(t) for size, t in tasks.items()}
    except (AttributeError, KeyError, TypeError, ValueError):
        raise ValueError("STOP") from None


def _maxima(by_size):
    verified = max((size for size, state in by_size.items() if state == PASS), default=None)
    possible = max((size for size, state in by_size.items() if state != FAIL), default=None)
    return verified, possible


def _answer(signal_id, fixed):
    by_size = {size: feed.any_of(fixed[size].values()) for size in feed.SIZES}
    verified, possible = _maxima(by_size)
    common = [
        offset for offset in feed.OFFSETS if all(fixed[size][offset] == PASS for size in feed.SIZES)
    ]
    return dict(
        signal_id=signal_id,
        verified_shares=verified,
        possible_shares=possible,
        by_size={str(size): state for size, state in by_size.items()},
        common_offsets=common,
    )


def capacity(g):
    """Доказанный максимум и верхняя граница по одному сигналу на заданной сетке"""
    signal_id, _, fixed = _fixed(g)
    return _answer(signal_id, fixed)


def _prefix(fixed):
    """Один отступ одновременно для выбранного размера и всех меньших"""
    by_size = {}
    common = {b: PASS for b in feed.OFFSETS}
    for size in feed.SIZES:
        common = {b: feed.all_of((common[b], fixed[size][b])) for b in feed.OFFSETS}
        by_size[size] = feed.any_of(common.values())
    return by_size


def _protected_offset(s):
    """Самый широкий защищенный лимит, выбранный до просмотра исходов"""
    direction = {"BUY": 1, "SELL": -1}[s["side"]]
    mid, limits = s["mid_usd"], s["limits"]
    safe = [
        b for b in feed.OFFSETS
        if 10_000 * direction * (limits[b] - mid) + 3 * limits[b] <= 10 * mid
    ]
    return max(safe, key=lambda b: (direction * limits[b], -b), default=None)


def _blocker(cases, state):
    if state != FAIL:
        return state.lower()
    quantity = any(r["q_hi"] < r["shares"] for r in cases)
    price = any(r["q_lo"] > 0 and feed.outcome(r, full=False) == FAIL for r in cases)
    if quantity and price:
        return "quantity_and_price"
    if quantity:
        return "quantity_only"
    if price:
        return "price_only"
    raise ValueError("STOP")


def _implication(fixed, single):
    """Исход меньшей заявки при подтвержденном успехе большей"""
    joint, separate = Counter(), Counter()
    for small, large in combinations(feed.SIZES, 2):
        for offset in feed.OFFSETS:
            if fixed[large][offset] == PASS:
                joint[fixed[small][offset]] += 1
            for small_state, large_state in zip(single[small][offset], single[large][offset], strict=True):
                if large_state == PASS:
                    separate[small_state] += 1
    return joint, separate


def _hist(values):
    counts = Counter(values)
    return {str(size): counts[size] for size in feed.SIZES} | {"NONE": counts[None]}


def _counts(counter, keys=STATUSES):
    return {key: counter[key] for key in keys}


def _examples(examples, answer, tasks, fixed, largest):
    verified = answer["verified_shares"]
    possible = answer["possible_shares"]
    if "reduction" not in examples and verified is not None and verified < largest:
        b = next(b for b in feed.OFFSETS if fixed[verified][b] == PASS)
        orig_state = fixed[largest][b]
        case = next(r for r in tasks[largest]["orders"][b] if feed.outcome(r) == orig_state)
        examples["reduction"] = {
            "signal_id": answer["signal_id"],
            "smaller_task_id": tasks[verified]["task_id"],
            "smaller_size": verified,
            "offset_bp": b,
            "largest_task_id": tasks[largest]["task_id"],
            "largest_status": answer["by_size"][str(largest)],
            "largest_status_at_offset": orig_state,
            "case_id": case["case_id"],
            "delay_ms": case["delay_ms"],
            "q_lo": case["q_lo"],
            "q_hi": case["q_hi"],
        }

    if "unknown" not in examples and possible != verified:
        b = next(b for b in feed.OFFSETS if fixed[possible][b] == UNKNOWN)
        case = next(r for r in tasks[possible]["orders"][b] if feed.outcome(r) == UNKNOWN)
        examples["unknown"] = {
            "signal_id": answer["signal_id"],
            "verified_shares": verified,
            "possible_shares": possible,
            "offset_bp": b,
            "case_id": case["case_id"],
            "delay_ms": case["delay_ms"],
            "q_lo": case["q_lo"],
            "q_hi": case["q_hi"],
            "visible_t_bp": str(case["total_bps_signal"]),
        }


def study():
    """Один раз загрузить подготовленные исходы и собрать сводки"""
    signals = {s["signal_id"]: s for s in feed.signals()}
    if len(signals) != 72:
        raise ValueError("STOP")
    protected = {sid: _protected_offset(s) for sid, s in signals.items()}
    groups = defaultdict(list)
    for task in feed.tasks():
        sid = task["signal"]["signal_id"]
        if task["signal"] != signals.get(sid):
            raise ValueError("STOP")
        groups[sid].append(task)
    if groups.keys() != signals.keys():
        raise ValueError("STOP")

    verified, possible, common_verified, common_possible = [], [], [], []
    safe_verified, safe_possible = [], []
    safe_reduced = 0
    joint, separate, reductions = Counter(), Counter(), Counter()
    by_size = {size: Counter() for size in feed.SIZES}
    by_prefix = {size: Counter() for size in feed.SIZES}
    blockers = {size: Counter() for size in feed.SIZES}
    examples = {}
    largest = max(feed.SIZES)
    for sid, group in sorted(groups.items()):
        _, tasks, fixed = _fixed(group)
        answer = _answer(sid, fixed)
        prefix = _prefix(fixed)
        prefix_lo, prefix_hi = _maxima(prefix)
        verified.append(answer["verified_shares"])
        possible.append(answer["possible_shares"])
        common_verified.append(prefix_lo)
        common_possible.append(prefix_hi)
        if protected[sid] is not None:
            lo, hi = _maxima({size: fixed[size][protected[sid]] for size in feed.SIZES})
            safe_verified.append(lo)
            safe_possible.append(hi)
            safe_reduced += lo != verified[-1]

        if verified[-1] is not None and verified[-1] < largest:
            reductions[answer["by_size"][str(largest)]] += 1
        single = {}
        for size, task in tasks.items():
            by_size[size][answer["by_size"][str(size)]] += 1
            by_prefix[size][prefix[size]] += 1
            single[size] = {}
            for b, cases in task["orders"].items():
                single[size][b] = tuple(feed.outcome(r) for r in cases)
                blockers[size][_blocker(cases, fixed[size][b])] += 1
        j, s = _implication(fixed, single)
        joint.update(j)
        separate.update(s)
        _examples(examples, answer, tasks, fixed, largest)

    non_pass = len(groups) - by_size[largest][PASS]
    recovered = sum(reductions.values())
    pair_count = len(groups) * len(feed.OFFSETS) * comb(len(feed.SIZES), 2)
    return {
        "status": "OK",
        "signals": len(groups),
        "verified_max_counts": _hist(verified),
        "possible_max_counts": _hist(possible),
        "higher_max_not_ruled_out": sum(a != b for a, b in zip(verified, possible, strict=True)),
        "common_verified_max_counts": _hist(common_verified),
        "common_possible_max_counts": _hist(common_possible),
        "common_verified_max_reduced": sum(a != b for a, b in zip(verified, common_verified, strict=True)),
        "common_possible_max_reduced": sum(a != b for a, b in zip(possible, common_possible, strict=True)),
        "reduction_from_largest": {
            "from_fail": reductions[FAIL],
            "from_unknown": reductions[UNKNOWN],
            "recovered": recovered,
            "largest_not_pass": non_pass,
            "fraction_of_largest_not_pass": str(Fraction(recovered, non_pass)) if non_pass else None,
        },
        "implications": {
            "all_delays": {"pairs": pair_count, "larger_pass": sum(joint.values()), "smaller": _counts(joint)},
            "one_delay": {
                "pairs": pair_count * len(feed.DELAYS),
                "larger_pass": sum(separate.values()),
                "smaller": _counts(separate),
            },
        },
        "protected": {
            "no_limit": len(groups) - len(safe_verified),
            "eligible": len(safe_verified),
            "verified_max_counts": _hist(safe_verified),
            "possible_max_counts": _hist(safe_possible),
            "fewer_verified_shares": safe_reduced,
        },
        "by_size": [
            {
                "shares": size,
                "signals": len(groups),
                "single_size": _counts(by_size[size]),
                "including_smaller": _counts(by_prefix[size]),
                "fixed_offsets": len(groups) * len(feed.OFFSETS),
                "offset_outcomes": _counts(blockers[size], BLOCKERS),
            }
            for size in feed.SIZES
        ],
        "examples": examples,
    }
