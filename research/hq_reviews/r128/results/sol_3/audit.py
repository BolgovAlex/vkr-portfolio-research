"""Сверка прав на тех же путях и сессиях, что в R127"""

import json
from collections import Counter, defaultdict
from hashlib import sha256

from api import END, UNKNOWN


PREFIX = "2013-01-31"
SOURCE_NAMES = ("base", "correction", "overlay", "split", "distribution")
MONTH_FIELDS = (
    "paths", "sessions", "entries", "path_rows", "r127_quotes", "r127_values",
    "r127_valued_cash_issue", "calendar_gaps", "r127_basis_paths", "r128_basis_paths",
    "basis_located_paths", "basis_resolved_paths", "basis_resolved_unpriced",
    "basis_flags_located", "basis_flags_resolved",
    "r127_cash_paths", "r128_cash_terms_paths", "cash_flag_entry_excluded",
    "cash_paths_resolved_by_terms", "cash_flag_dates_located", "cash_terms_resolved",
    "cash_resolved_correction", "cash_resolved_overlay", "dividend_candidates", "known_cash_rights",
    "known_planned_dates", "pay_in_another_month", "pay_in_another_month_upper",
    "right_day_dividends", "right_day_cash_rights",
    "shared_dividends", "shared_cash_rights", "shared_pay_other_month",
    "shared_pay_other_month_upper", "shared_duplicate_cash_lower", "shared_duplicate_cash_upper",
    "shared_duplicate_observations", "stock_entitlements", "carried_on_unpriced_bridges",
    "unpriced_bridges_with_carry", "known_terms_unknown_amount",
)


def _records(frame, old, day):
    return [row for row in frame["actions"] if old < row["day"] <= day]


def _bridge(frame, next_frame=None):
    old, new = frame["start"], frame["day"]
    day = next_frame["span"][1] if next_frame is not None else new
    days = list(frame["span"][1:])
    if next_frame is not None:
        days.append(day)
    nominal = list(frame["nominal"])
    actions = _records(frame, old, day)
    if next_frame is not None:
        nominal.extend(row for row in next_frame["nominal"] if row["date"] <= day)
        actions.extend(_records(next_frame, old, day))
    selected = defaultdict(list)
    left_keys = set()
    for row in nominal:
        if row["anchor"] in (old, new) and old < row["date"] <= day:
            selected[row["security_id"]].append(row)
            if row["anchor"] == old:
                left_keys.add(row["security_id"])
    return old, new, day, days, actions, selected, sorted(left_keys)


def _record(result, counts, reasons, stage):
    for date in result["basis_flag_linked"]:
        counts["basis_flags_located"] += 1
        stage[("UNIT_BASIS_LINKED", date[:7])] += 1
    for date in result["basis_flag_repaired"]:
        counts["basis_flags_resolved"] += 1
        stage[("UNIT_BASIS_RESOLVED", date[:7])] += 1
    counts["basis_located_paths"] += bool(result["basis_flag_linked"])
    counts["cash_flag_dates_located"] += len(result["cash_flag_linked"])
    counts["cash_terms_resolved"] += len(result["cash_terms_repaired"])
    cash_repaired = set(result["cash_terms_repaired"])
    for row in result["events"]:
        reasons[row["kind"], row["ownership"], row["reason"]] += 1
        if row["day"] in cash_repaired and row["kind"] == "dividend":
            counts["cash_resolved_correction"] += "correction" in row["evidence"]
            counts["cash_resolved_overlay"] += "overlay" in row["evidence"]
            stage[("CASH_TERMS_RESOLVED", row["day"][:7])] += 1
    return result["entry_day"], bool(result["cash_terms_unresolved"])


def _rights_counts(result, ending, both, has_price, counts):
    known_carry = 0
    for e in result["events"]:
        if e["ownership"] != "OLD_HOLDER":
            continue
        if e["kind"] == "distribution":
            counts["stock_entitlements"] += e["stock_entitlement"] is not None
            known_carry += e["stock_entitlement"] is not None
        if e["kind"] != "dividend":
            if e["occurrence"] == "SAME_EVENT":
                counts["shared_duplicate_observations"] += 1
            continue
        counts["dividend_candidates"] += 1
        confirmed = e["amount_usd"] is not None
        dated = e["payable_on"] is not None
        counts["known_cash_rights"] += confirmed
        counts["known_planned_dates"] += dated
        counts["known_terms_unknown_amount"] += e["terms_known"] and not confirmed
        known_carry += confirmed
        next_month = dated and e["payable_on"][:7] != e["day"][:7]
        counts["pay_in_another_month"] += confirmed and next_month
        counts["pay_in_another_month_upper"] += next_month or not dated
        on_right = e["day"] == ending
        counts["right_day_dividends"] += on_right
        counts["right_day_cash_rights"] += confirmed and on_right
        shared = both and on_right
        if shared:
            counts["shared_dividends"] += 1
            counts["shared_cash_rights"] += confirmed
            counts["shared_pay_other_month"] += confirmed and next_month
            counts["shared_pay_other_month_upper"] += next_month or not dated
            counts["shared_duplicate_cash_lower"] += confirmed and e["occurrence"] == "SAME_EVENT"
            counts["shared_duplicate_cash_upper"] += e["occurrence"] in ("SAME_EVENT", "CONFLICT")
        if e["occurrence"] == "SAME_EVENT":
            counts["shared_duplicate_observations"] += 1
    if not has_price and known_carry:
        counts["carried_on_unpriced_bridges"] += known_carry
        counts["unpriced_bridges_with_carry"] += 1


def _window(frame, next_frame, core, baseline, reasons, stage, digest):
    old, new, day, days, actions, selected, left_keys = _bridge(frame, next_frame)
    closes = Counter()
    for sid in left_keys:
        rows = selected[sid]
        own = [r for r in rows if r["anchor"] == old]
        present = {r["date"] for r in own if r["kind"] == "path"}
        gaps = set(days) - present
        prior = baseline(old, sid, days, rows)
        result = core(old, new, sid, day, rows, actions, expected_days=days)
        closes["paths"] += 1
        closes["calendar_gaps"] += bool(gaps)
        closes["sessions"] += len(days)
        closes["path_rows"] += len(present)
        closes["entries"] += sum(row["kind"] == "entry" for row in own)
        closes["r127_quotes"] += sum(r["price"] is not None for r in prior.values())
        closes["r127_values"] += sum(r["valuation"] is not None for r in prior.values())
        closes["r127_valued_cash_issue"] += sum(
            r["valuation"] is not None and r["cash_issue"] is True for r in prior.values()
        )
        old_last = prior[day]
        old_basis = old_last["basis"] == UNKNOWN
        new_basis = result["basis"] == UNKNOWN or bool(gaps)
        old_cash = old_last["cash_issue"] is True
        entry, pending_terms = _record(result, closes, reasons, stage)
        raw_cash_flags = {d for d, r in prior.items() if r["cash_flag"] is True}
        entry_flag = entry in raw_cash_flags or (entry is not None and prior[entry]["event"] == "unresolved_cash_amount_or_payment")
        closes["r127_basis_paths"] += old_basis
        closes["r128_basis_paths"] += new_basis
        closes["basis_resolved_paths"] += old_basis and not new_basis
        closes["basis_resolved_unpriced"] += old_basis and not new_basis and old_last["price"] is None
        closes["r127_cash_paths"] += old_cash
        closes["r128_cash_terms_paths"] += pending_terms
        closes["cash_flag_entry_excluded"] += entry_flag
        closes["cash_paths_resolved_by_terms"] += old_cash and not pending_terms and bool(result["cash_terms_repaired"])
        both = any(row["anchor"] == new and row["kind"] == "entry" and row["date"] == day for row in rows)
        _rights_counts(result, day, both, old_last["price"] is not None, closes)
        if day <= PREFIX:
            line = json.dumps([old, new, day, sid, result], sort_keys=True, default=str, allow_nan=False)
            digest.update((line + "\n").encode())
    return dict(signal=old, next_signal=new, bridge=day, **{key: closes[key] for key in MONTH_FIELDS})


def audit(feed, root, asof, core, baseline):
    calendar, history = [], []
    source_rows, reasons, stage = Counter(), Counter(), Counter()
    digest = sha256()
    previous = None
    for frame in feed.frames(asof, root, include=("nominal", "actions")):
        source_rows.update(r["source"] for r in frame["actions"])
        if previous is not None and previous["start"] is not None and feed.FIRST <= previous["start"] <= feed.LAST:
            row = _window(previous, frame, core, baseline, reasons, stage, digest)
            calendar.append(row)
        previous = frame
    if asof == END and previous is not None:
        calendar.append(_window(previous, None, core, baseline, reasons, stage, digest))
    totals = Counter()
    for row in calendar:
        totals.update({k: row[k] for k in MONTH_FIELDS})
    for row in calendar:
        if row["bridge"] <= PREFIX:
            history.append(row)
    return dict(
        monthly=calendar, totals=totals, sources={name: source_rows[name] for name in SOURCE_NAMES},
        reasons=reasons, stage=stage, prefix=dict(
            cutoff=PREFIX, fingerprint=digest.hexdigest(), signals=len(history),
            paths=sum(r["paths"] for r in history), sessions=sum(r["sessions"] for r in history),
        ),
    )
