"""Сравнение альтернатив задержки внутри одного поручения R23"""

from collections import Counter, defaultdict
from fractions import Fraction as Q
from statistics import median

from r186 import feed


DELAYS = (0, 100, 1000)
PAIRS = ((0, 100), (0, 1000), (100, 1000))
ENDPOINT_PAIR = PAIRS.index((0, 1000))
METRICS = ("a", "p", "t")
TRANSITIONS = ("pass_pass", "pass_over", "over_pass", "over_over")
BUDGET_BP = 10


def _require(ok, label):
    if not ok:
        raise ValueError("STOP " + label)


def _text(value):
    return None if value is None else str(value)


def _positive(row):
    return row["scope"] == "COMPLETE" and row["q_lo"] > 0


def _rates(row):
    if not _positive(row):
        return None
    a, pre_fee, t = (
        row.get(key) for key in ("slippage_bps_arrival", "pre_fee_usd", "total_bps_signal")
    )
    _require(all(type(x) in (Q, int) for x in (a, pre_fee, t)), "нет точных ставок")
    p = 10000 * Q(pre_fee) / (row["q_lo"] * Q(row["signal_mid_usd"]))
    return {"a": Q(a), "p": p, "t": Q(t)}


def _ordered(group):
    _require(type(group) in (list, tuple) and len(group) == 3, "нужны три альтернативы")
    _require(all(type(row) is dict and type(row.get("delay_ms")) is int for row in group), "задержка")
    ordered = sorted(group, key=lambda row: row["delay_ms"])
    _require(tuple(row["delay_ms"] for row in ordered) == DELAYS, "набор задержек")
    first = ordered[0]
    order_id = first.get("order_id")
    _require(isinstance(order_id, str) and order_id, "ключ поручения")
    common = ("order_id", "symbol", "side", "shares", "offset_bp", "signal_ns", "signal_mid_usd")
    _require(all(row.get(k) == first.get(k) for row in ordered for k in common), "разные поручения")
    cases = [row.get("case_id") for row in ordered]
    _require(all(isinstance(k, str) and k for k in cases) and len(set(cases)) == 3, "ключ случая")
    shares, signal, mid = (first.get(k) for k in ("shares", "signal_ns", "signal_mid_usd"))
    _require(type(shares) is int and shares > 0 and type(signal) is int, "размер или время сигнала")
    _require(type(mid) in (Q, int) and mid > 0, "середина сигнала")

    for row in ordered:
        arrival = row.get("arrival_ns")
        _require(
            type(arrival) is int and arrival == signal + row["delay_ms"] * 1_000_000,
            "время прихода",
        )
        lo, hi, status, scope = (row.get(k) for k in ("q_lo", "q_hi", "status", "scope"))
        _require(type(lo) is int and type(hi) is int and 0 <= lo <= hi <= shares, "количество")
        if status == "UNKNOWN":
            _require(scope == "VISIBLE_ONLY" and lo < hi and row.get("reason") == "DEPTH", "граница глубины")
        else:
            expected = "FULL" if lo == shares else "REJECT" if lo == 0 else "PARTIAL"
            _require(scope == "COMPLETE" and lo == hi and status == expected, "статус исполнения")
    return ordered


def _budget(early, late):
    left = "over" if early > BUDGET_BP else "pass"
    right = "over" if late > BUDGET_BP else "pass"
    return left + "_" + right


def compare(group):
    ordered = _ordered(group)
    alternatives = {row["delay_ms"]: row for row in ordered}
    rates = {delay: _rates(row) for delay, row in alternatives.items()}
    pairs = []
    for early, late in PAIRS:
        a, b = alternatives[early], alternatives[late]
        left, right = rates[early], rates[late]
        comparable = left is not None and right is not None
        quantity_known = a["scope"] == b["scope"] == "COMPLETE"
        pairs.append(
            {
                "early_ms": early,
                "late_ms": late,
                "delta_q": b["q_lo"] - a["q_lo"] if quantity_known else None,
                **{f"delta_{k}_bp": _text(right[k] - left[k]) if comparable else None for k in METRICS},
                "budget": {k: _budget(left[k], right[k]) if comparable else None for k in METRICS},
            }
        )
    return {
        "order_id": ordered[0]["order_id"],
        "all_positive": all(rates[d] is not None for d in DELAYS),
        "all_full": all(row["status"] == "FULL" for row in ordered),
        "pairs": pairs,
    }


def _median(values):
    return median(values) if values else None


def _quantity(pairs):
    delta = [p["delta_q"] for p in pairs if p["delta_q"] is not None]
    return {
        "n": len(delta),
        "lower": sum(x < 0 for x in delta),
        "same": sum(x == 0 for x in delta),
        "higher": sum(x > 0 for x in delta),
        "median_delta": _text(_median([Q(x) for x in delta])),
    }


def _paired(pairs):
    values = {}
    for key in METRICS:
        defined = [row for row in pairs if row[f"delta_{key}_bp"] is not None]
        delta = [Q(row[f"delta_{key}_bp"]) for row in defined]
        transitions = Counter(row["budget"][key] for row in defined)
        values[key] = {
            "n": len(delta),
            "median_delta_bp": _text(_median(delta)),
            "better": sum(x < 0 for x in delta),
            "same": sum(x == 0 for x in delta),
            "worse": sum(x > 0 for x in delta),
            "budget": {code: transitions[code] for code in TRANSITIONS},
        }
    return {"orders": len(pairs), "metrics": values, "quantity": _quantity(pairs)}


def _basis(records, key):
    active = [answer for _, answer in records if answer[key]]
    return {
        "orders": len(active),
        "pairs": [
            {"early_ms": early, "late_ms": late, **_paired([r["pairs"][i] for r in active])}
            for i, (early, late) in enumerate(PAIRS)
        ],
    }


def _levels(rows):
    rates = [_rates(row) for row in rows]
    return {
        "n": len(rates),
        "metrics": {
            key: {
                "median_bp": _text(_median([r[key] for r in rates])),
                "over_budget": sum(r[key] > BUDGET_BP for r in rates),
            }
            for key in METRICS
        },
    }


def _subtract(left, right):
    return None if left is None or right is None else Q(left) - Q(right)


def _over_pct(level, metric):
    return Q(100 * level["metrics"][metric]["over_budget"], level["n"]) if level["n"] else None


def _selection_effect(unpaired, matched):
    result = {}
    for k in METRICS:
        a, b = (s["metrics"][k]["median_bp"] for s in unpaired)
        x, y = (s["metrics"][k]["median_bp"] for s in matched)
        early_shift, late_shift = _subtract(a, x), _subtract(b, y)
        early_over, late_over = (_over_pct(s, k) for s in unpaired)
        common_early_over, common_late_over = (_over_pct(s, k) for s in matched)
        unpaired_budget = _subtract(late_over, early_over)
        matched_budget = _subtract(common_late_over, common_early_over)
        result[k] = {
            "unpaired_delta_bp": _text(_subtract(b, a)),
            "matched_difference_of_medians_bp": _text(_subtract(y, x)),
            "early_selection_bp": _text(early_shift),
            "late_selection_bp": _text(late_shift),
            "net_selection_bp": _text(_subtract(late_shift, early_shift)),
            "unpaired_budget_change_pp": _text(unpaired_budget),
            "matched_budget_change_pp": _text(matched_budget),
            "budget_selection_pp": _text(_subtract(unpaired_budget, matched_budget)),
        }
    return result


def _endpoints(records):
    endpoint = [(r[0], r[1000], answer["pairs"][ENDPOINT_PAIR]) for r, answer in records]
    both = [(a, b, p) for a, b, p in endpoint if _positive(a) and _positive(b)]
    unpaired = (
        _levels([a for a, _, _ in endpoint if _positive(a)]),
        _levels([b for _, b, _ in endpoint if _positive(b)]),
    )
    matched = (
        _levels([a for a, _, _ in both]),
        _levels([b for _, b, _ in both]),
    )
    status_pairs = Counter((a["status"], b["status"]) for a, b, _ in endpoint)
    return {
        "orders": len(endpoint),
        "positive_both": len(both),
        "positive_only_early": unpaired[0]["n"] - len(both),
        "positive_only_late": unpaired[1]["n"] - len(both),
        "positive_neither": len(endpoint) - unpaired[0]["n"] - unpaired[1]["n"] + len(both),
        "status_pairs": [
            {"early": early, "late": late, "n": n} for (early, late), n in sorted(status_pairs.items())
        ],
        "unpaired": {"early": unpaired[0], "late": unpaired[1]},
        "matched_levels": {"early": matched[0], "late": matched[1]},
        "matched_deltas": _paired([p for _, _, p in both]),
        "same_q": _paired([p for _, _, p in both if p["delta_q"] == 0]),
        "changed_q": _paired([p for _, _, p in both if p["delta_q"] != 0]),
        "selection_effect": _selection_effect(unpaired, matched),
        "quantity_complete": _quantity([p for _, _, p in endpoint]),
    }


def _opposite_example(records):
    opposite = []
    for alternatives, answer in records:
        pair = answer["pairs"][ENDPOINT_PAIR]
        a, t = pair["delta_a_bp"], pair["delta_t_bp"]
        if a is not None and Q(a) * Q(t) < 0:
            opposite.append((alternatives, answer, abs(Q(t) - Q(a))))
    if not opposite:
        return {"n": 0, "both_full": 0, "example": None}

    def full_endpoints(item):
        alternatives = item[0]
        return alternatives[0]["status"] == alternatives[1000]["status"] == "FULL"

    choices, result, _ = min(
        opposite, key=lambda item: (-full_endpoints(item), -item[2], item[1]["order_id"])
    )
    return {
        "n": len(opposite),
        "both_full": sum(full_endpoints(item) for item in opposite),
        "example": {
            "order_id": result["order_id"],
            "pair": result["pairs"][ENDPOINT_PAIR],
            "early": _witness_row(choices[0]),
            "late": _witness_row(choices[1000]),
        },
    }


def _witness_row(row):
    return {
        "case_id": row["case_id"],
        "status": row["status"],
        "side": row["side"],
        "q": row["q_lo"],
        "signal_mid_usd": _text(row["signal_mid_usd"]),
        "arrival_mid_usd": _text(row["arrival_mid_usd"]),
        "vwap_usd": _text(row["vwap_usd"]),
        "rates_bp": {k: _text(value) for k, value in _rates(row).items()},
    }


def study():
    rows = feed.cases()
    groups = defaultdict(list)
    _require(len({row["case_id"] for row in rows}) == len(rows), "повтор случая")
    for row in rows:
        groups[row["order_id"]].append(row)
    records = [
        ({row["delay_ms"]: row for row in group}, compare(group)) for group in groups.values()
    ]
    sizes = defaultdict(list)
    for alternatives, answer in records:
        sizes[alternatives[0]["shares"]].append((alternatives, answer))
    return {
        "cases": len(rows),
        "orders": len(records),
        "all_positive": _basis(records, "all_positive"),
        "all_full": _basis(records, "all_full"),
        "zero_to_1000": _endpoints(records),
        "by_shares": {
            str(size): {
                "all_positive": _paired([a["pairs"][ENDPOINT_PAIR] for _, a in block if a["all_positive"]]),
                "all_full": _paired([a["pairs"][ENDPOINT_PAIR] for _, a in block if a["all_full"]]),
                "zero_to_1000": _endpoints(block),
            }
            for size, block in sorted(sizes.items())
        },
        "opposite_a_t": _opposite_example(records),
    }
