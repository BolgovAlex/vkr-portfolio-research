"""Пороги зависимости от ценового источника для одного выпуска"""

from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction


UNITS = ("cents", "bp")
AXES = ("BUY_ONLY", "SELL_ONLY", "EQUAL")


@dataclass(frozen=True)
class Quote:
    signal: str
    session: str
    side: str
    price: int
    limit: int

    def margin(self, unit):
        cents = self.limit - self.price if self.side == "BUY" else self.price - self.limit
        return cents if unit == "cents" else Fraction(10000 * cents, self.price)

    def positive_bound(self, unit):
        return self.price if unit == "cents" else 10000


@dataclass(frozen=True)
class Gap:
    raw: dict
    use_date: str
    kind: str
    entries: tuple[Quote, ...]
    clean_entries: tuple[Quote, ...]
    rejected: tuple[Quote, ...]
    first_exit: Quote | None
    past_exits: tuple[Quote, ...]
    missing_past_exit_dates: tuple[str, ...]
    first_earlier_source: str
    first_exit_session: str
    successor_stop_signal: str
    settlement: str
    release: str

    def buy_limit(self, unit, clean=True):
        return largest(self.clean_entries if clean else self.entries, unit)


def gap_key(row):
    return row["signal"], row["date"], row["security_id"]


def source_date(row):
    return row.get("first_possible_date") or row["date"]


def quote(row, side):
    name = side.lower()
    status = row.get(f"{name}_status", "UNKNOWN")
    if status == "UNKNOWN":
        return None
    price, limit = int(row["execution_cents"]), int(row[f"{name}_limit_cents"])
    if price <= 0 or limit <= 0:
        raise ValueError(f"{row['execution']}/{row['security_id']}: неположительная цена или лимит")
    result = Quote(row["signal"], row["execution"], side, price, limit)
    margin = result.margin("cents")
    if status != ("PASS" if margin >= 0 else "LIMIT_FAIL"):
        raise ValueError(f"{row['execution']}/{row['security_id']}: цена расходится со статусом {name}")
    recorded = row.get(f"{name}_margin_cents", "")
    if recorded and int(recorded) != margin:
        raise ValueError(f"{row['execution']}/{row['security_id']}: запас расходится со строкой {name}")
    return result


def largest(quotes, unit):
    return max(quotes, key=lambda item: (item.margin(unit), item.session), default=None)


def first_whole_after(value):
    return max(0, value // 1 + 1)


def first_valid_whole_refusal(quote_, unit):
    whole = first_whole_after(quote_.margin(unit))
    return whole if quote_.side == "BUY" or whole < quote_.positive_bound(unit) else ""


def required_while_held(source):
    fields = ("close_if_held_before", "execution_if_nonzero_order", "signal_mark_if_held")
    return any(source.get(field) == "1" for field in fields) or not any(field in source for field in fields)


def prior_source(entry, target_day, gaps):
    return min((
        source_date(other) for other in gaps
        if source_date(other) < target_day and (
            other.get("signal_mark_if_active") == "1"
            or entry.session <= source_date(other) and required_while_held(other)
        )
    ), default="")


def preceding_spells(rows, current):
    window = rows[current]
    if window["cohort"] not in ("ACTIVE", "OLD"):
        raise ValueError(f"{window['signal']}/{window['security_id']}: неизвестная группа")
    last_active = current
    while last_active >= 0 and rows[last_active]["cohort"] == "OLD":
        last_active -= 1
    old = rows[last_active + 1 : current + 1]
    first_active = last_active
    while first_active > 0 and rows[first_active - 1]["cohort"] == "ACTIVE":
        first_active -= 1
    return rows[max(0, first_active) : last_active + 1], old


def make_gap(row, rows, current, issue_gaps, settlements, next_signals):
    day = source_date(row)
    active, old = preceding_spells(rows, current)
    buys = [quote(item, "BUY") for item in active if item["execution"] <= day]
    entries = tuple(item for item in buys if item is not None and item.margin("cents") >= 0)
    rejected = tuple(item for item in buys if item is not None and item.margin("cents") < 0)
    prior_by_entry = [prior_source(item, day, issue_gaps) for item in entries]
    clean = tuple(item for item, gate in zip(entries, prior_by_entry, strict=True) if not gate)
    earlier = min((gate for gate in prior_by_entry if gate), default="")
    first_exit_session = old[0]["execution"] if old else ""
    first_exit = quote(old[0], "SELL") if old else None
    past = [(item["execution"], quote(item, "SELL")) for item in old if item["execution"] < day]
    past_exits = tuple(item for _, item in past if item is not None)
    unknowns = tuple(session for session, item in past if item is None)
    record = settlements.get(first_exit_session, {})
    settle, release = (record.get(field, "") for field in ("settlement_t_plus_2", "first_open_strictly_after"))
    if settle in ("UNKNOWN", None) or release in ("UNKNOWN", None):
        settle = release = ""

    if row.get("signal_mark_if_active") == "1":
        kind = "ACTIVE_MARK_REQUIRED"
    elif not entries:
        kind = "BUY_SOURCE_UNKNOWN" if any(item is None for item in buys) else "NO_ADMISSIBLE_ENTRY"
    elif len(old) > 1:
        kind = "AFTER_FIRST_EXIT_WINDOW"
    elif not clean:
        kind = "AFTER_EARLIER_SOURCE_GAP"
    elif not old:
        kind = "ACTIVE_IF_ADMITTED_ENTRY"
    elif day <= first_exit_session:
        kind = "PRICE_NEEDED_TO_CHECK_FIRST_EXIT"
    elif first_exit is None:
        kind = "FIRST_EXIT_SOURCE_UNKNOWN"
    else:
        kind = "FIRST_EXIT_WINDOW_IF_SALE_REFUSED"

    return Gap(row, day, kind, entries, clean, rejected, first_exit, past_exits, unknowns, earlier,
               first_exit_session, next_signals.get(old[0]["signal"], "") if old else "", settle, release)


def supporting_gap(gap, buy, sell, unit):
    if gap.kind == "ACTIVE_MARK_REQUIRED":
        return True
    upper = gap.buy_limit(unit)
    if upper is None or buy > upper.margin(unit):
        return False
    if gap.kind in {"ACTIVE_IF_ADMITTED_ENTRY", "PRICE_NEEDED_TO_CHECK_FIRST_EXIT"}:
        return True
    if gap.kind == "FIRST_EXIT_WINDOW_IF_SALE_REFUSED":
        exit_ = gap.first_exit
        return exit_ is not None and exit_.margin(unit) < sell < exit_.positive_bound(unit)
    return False


def row_for_gap(gap, baseline):
    row = gap.raw
    result = {
        "signal": row["signal"], "date": row["date"], "security_id": row["security_id"],
        "symbol": baseline.get("symbol", ""),
        "cohort": row["cohort"], "source_status": row["status"],
        "source_date": gap.use_date, "baseline_applicability": baseline.get("applicability", ""),
        "condition": gap.kind,
        "earlier_source_gap": gap.first_earlier_source,
        "first_exit_session": gap.first_exit_session,
        "stop_at_next_signal_if_first_exit_refused": gap.successor_stop_signal,
        "first_exit_t_plus_2": gap.settlement, "first_exit_release": gap.release,
        "missing_exit_prices_before_source": "|".join(gap.missing_past_exit_dates),
    }
    rejected = largest(gap.rejected, "cents")
    result["best_rejected_entry_session"] = rejected.session if rejected else ""
    result["best_rejected_entry_margin_cents"] = rejected.margin("cents") if rejected else ""
    for unit in UNITS:
        buy = gap.buy_limit(unit)
        buy_conditional = gap.buy_limit(unit, clean=False)
        sell = gap.first_exit
        hypothetical = largest(gap.past_exits, unit)
        first_fail = first_valid_whole_refusal(sell, unit) if sell else ""
        dual_after = (
            first_whole_after(sell.margin(unit))
            if sell and buy and gap.kind == "FIRST_EXIT_WINDOW_IF_SALE_REFUSED"
            else None
        )
        result.update({
            f"buy_session_{unit}": buy.session if buy else "",
            f"buy_max_inclusive_{unit}": buy.margin(unit) if buy else "",
            f"buy_first_refusal_whole_{unit}": first_whole_after(buy.margin(unit)) if buy else "",
            f"buy_session_ignoring_prior_gap_{unit}": buy_conditional.session if buy_conditional else "",
            f"buy_max_inclusive_ignoring_prior_gap_{unit}": buy_conditional.margin(unit) if buy_conditional else "",
            f"first_exit_refused_above_{unit}": sell.margin(unit) if sell else "",
            f"first_exit_refusal_whole_{unit}": first_fail,
            f"first_exit_positive_price_below_{unit}": sell.positive_bound(unit) if sell else "",
            f"carry_with_retries_requires_above_{unit}": hypothetical.margin(unit) if hypothetical else "",
            f"retry_binding_session_{unit}": hypothetical.session if hypothetical else "",
            f"equal_shock_first_new_whole_{unit}": (
                dual_after
                if dual_after is not None and supporting_gap(gap, dual_after, dual_after, unit)
                else ""
            ),
        })
    return result


def keys_at(gaps, axis, level, unit):
    buy = 0 if axis == "SELL_ONLY" else level
    sell = 0 if axis == "BUY_ONLY" else level
    return {
        gap_key(entry.raw) for entry in gaps if supporting_gap(entry, buy, sell, unit)
    }


def serialized(keys):
    return "|".join("/".join(key) for key in sorted(keys, key=lambda key: (key[1], key[2], key[0])))


def regimes(gaps, unit, axis):
    events = {Fraction(0)}
    nonpositive_sale = defaultdict(set)
    for gap in gaps:
        buy = gap.buy_limit(unit)
        if axis != "SELL_ONLY" and buy is not None and gap.kind in {
            "ACTIVE_IF_ADMITTED_ENTRY", "PRICE_NEEDED_TO_CHECK_FIRST_EXIT", "FIRST_EXIT_WINDOW_IF_SALE_REFUSED",
        }:
            events.add(Fraction(buy.margin(unit)))
        if axis != "BUY_ONLY" and gap.kind == "FIRST_EXIT_WINDOW_IF_SALE_REFUSED" and gap.first_exit is not None:
            events.add(max(Fraction(0), Fraction(gap.first_exit.margin(unit))))
            upper = Fraction(gap.first_exit.positive_bound(unit))
            nonpositive_sale[upper].add(gap_key(gap.raw))

    ordered = sorted(events | nonpositive_sale.keys())
    result = []
    for index, value in enumerate(ordered):
        before = (ordered[index - 1] + value) / 2 if index else None
        after = (value + ordered[index + 1]) / 2 if index + 1 < len(ordered) else value + Fraction(1, 2)
        at_keys = keys_at(gaps, axis, value, unit)
        before_keys = keys_at(gaps, axis, before, unit) if before is not None else at_keys
        after_keys = keys_at(gaps, axis, after, unit)
        if value and before_keys == at_keys == after_keys:
            continue
        next_whole = first_whole_after(value)
        whole_keys = keys_at(gaps, axis, next_whole, unit)
        result.append({
            "axis": axis, "unit": unit, "threshold": value,
            "gap_count_immediately_below": len(before_keys) if before is not None else "",
            "gap_count_at_equality": len(at_keys), "gap_count_immediately_above": len(after_keys),
            "new_gaps_at_equality": serialized(at_keys - before_keys),
            "removed_gaps_at_equality": serialized(before_keys - at_keys),
            "nonpositive_sale_keys_at_equality": serialized(nonpositive_sale.get(value, set()) & before_keys),
            "new_gaps_immediately_above": serialized(after_keys - at_keys),
            "removed_gaps_immediately_above": serialized(at_keys - after_keys),
            "first_whole_above": next_whole,
            "gap_count_at_first_whole_above": len(whole_keys),
            "new_gaps_at_first_whole_above": serialized(whole_keys - at_keys),
            "removed_gaps_at_first_whole_above": serialized(at_keys - whole_keys),
        })
    return result


def threshold_tables(limits, gaps, reachability, settlements):
    """Отдельные пороги и их пересечение при одинаковом ухудшении обеих сторон"""
    by_issue = defaultdict(list)
    by_gap_issue = defaultdict(list)
    baseline = {gap_key(row): row for row in reachability}
    signals = sorted({row["signal"] for row in limits})
    next_signals = dict(zip(signals[:-1], signals[1:], strict=True))
    for row in sorted(limits, key=lambda item: (item["signal"], item["security_id"])):
        by_issue[row["security_id"]].append(row)
    for row in gaps:
        by_gap_issue[row["security_id"]].append(row)

    analyses = []
    witnesses = {}
    seen = set()
    for row in sorted(gaps, key=lambda item: (item["date"], item["security_id"], item["signal"])):
        key = gap_key(row)
        issue = row["security_id"]
        rows = by_issue[issue]
        candidates = [i for i, current in enumerate(rows) if current["signal"] == row["signal"]]
        if key in seen or len(candidates) != 1 or key not in baseline or rows[candidates[0]]["cohort"] != row["cohort"]:
            raise ValueError(f"{'/'.join(key)}: несогласованный ключ пробела")
        seen.add(key)
        proof = make_gap(row, rows, candidates[0], by_gap_issue[issue], settlements, next_signals)
        analyses.append(proof)
        for item in (*proof.entries, *proof.rejected, *proof.past_exits, proof.first_exit):
            if item is not None:
                witnesses[issue, item.session, item.side] = item

    if seen != set(baseline) or len(seen) != len(reachability):
        raise ValueError("Разные множества ключей в пробелах и условиях")

    return {
        "gap_thresholds.csv": [row_for_gap(entry, baseline[gap_key(entry.raw)]) for entry in analyses],
        "threshold_witnesses.csv": [
            {
                "security_id": issue, "signal": item.signal, "session": session, "side": side,
                "price_cents": item.price, "limit_cents": item.limit,
                **{f"adverse_margin_{unit}": item.margin(unit) for unit in UNITS},
                **{f"first_refusal_whole_{unit}": first_valid_whole_refusal(item, unit) for unit in UNITS},
                "baseline_limit_satisfied": "YES" if item.margin("cents") >= 0 else "NO",
            }
            for (issue, session, side), item in sorted(witnesses.items())
        ],
        "threshold_regimes.csv": [row for unit in UNITS for axis in AXES for row in regimes(analyses, unit, axis)],
    }
