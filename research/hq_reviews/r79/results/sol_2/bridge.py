"""Причинный календарь потребности и отдельная сверка архива."""

from collections import Counter
from dataclasses import dataclass

from inputs import MODELS, SOURCE, YEARS, check


@dataclass(frozen=True)
class Demand:
    year: str
    date: str
    preceding_signal: str | None
    latest_signal: str | None
    active_before: frozenset
    history_before: frozenset
    active_close: frozenset
    history_close: frozenset


def build_calendar(days, active):
    """На дату сигнала состав обновляется только для запроса на его закрытии."""
    for year, dates in days.items():
        current = history = frozenset()
        latest = None
        for day in dates:
            prior_signal, prior_active, prior_history = latest, current, history
            if (year, day) in active:
                latest = day
                current = active[year, day]
                history = history | current
            yield Demand(year, day, prior_signal, latest, prior_active, prior_history, current, history)


class SetCatalog:
    def __init__(self):
        self._keys = {}
        self.rows = []
        self.add(frozenset())

    def add(self, values):
        key = tuple(sorted(values))
        if key not in self._keys:
            label = f"S{len(self.rows):04d}"
            self._keys[key] = label
            self.rows.append({"set_id": label, "size": len(key), "security_ids": "|".join(key)})
        return self._keys[key]


def legacy_keys(slices, year, day):
    return frozenset().union(*(slices[year, day, model].keys() for model in MODELS))


def observe_requirements(demand, ledger, catalog):
    """Старые остатки присоединяются после построения календаря."""
    year, day = demand.year, demand.date
    pre = legacy_keys(ledger.pre, year, day)
    post = legacy_keys(ledger.post, year, day)
    active, historical = demand.active_close, demand.history_close
    legacy_all = pre | post
    extra_post, extra_pre = post - active, pre - active
    extra_both = legacy_all - active
    outside = legacy_all - historical

    row = {
        "year": year,
        "date": day,
        "preceding_signal": demand.preceding_signal,
        "latest_signal": demand.latest_signal,
        "signal_close": demand.latest_signal == day,
        "active_before_set": catalog.add(demand.active_before),
        "cumulative_before_set": catalog.add(demand.history_before),
        "active_close_set": catalog.add(active),
        "cumulative_close_set": catalog.add(historical),
        "legacy_pre_set": catalog.add(pre),
        "legacy_post_set": catalog.add(post),
        "legacy_pre_extra_vs_active_set": catalog.add(extra_pre),
        "legacy_post_extra_vs_active_set": catalog.add(extra_post),
        "legacy_pre_or_post_extra_vs_active_set": catalog.add(extra_both),
        "legacy_pre_or_post_extra_vs_cumulative_set": catalog.add(outside),
        "active_without_legacy_holdings_set": catalog.add(active - legacy_all),
    }
    counts = {
        "sessions": 1,
        "signal_sessions": int(row["signal_close"]),
        "active_keys": len(active),
        "cumulative_keys": len(historical),
        "historical_extra_keys": len(historical - active),
        "legacy_pre_keys": len(pre),
        "legacy_post_keys": len(post),
        "legacy_pre_or_post_keys": len(legacy_all),
        "legacy_pre_extra_vs_active": len(extra_pre),
        "legacy_post_extra_vs_active": len(extra_post),
        "legacy_pre_or_post_extra_vs_active": len(extra_both),
        "legacy_pre_or_post_extra_vs_cumulative": len(outside),
        "legacy_post_extra_vs_cumulative": len(post - historical),
        "active_without_legacy_holdings": len(active - legacy_all),
        "active_plus_legacy_pre_or_post_keys": len(active | legacy_all),
        "sessions_with_legacy_outside_active": int(bool(extra_both)),
        "sessions_with_legacy_outside_cumulative": int(bool(outside)),
    }
    return row, counts


def follow_residual(ledger, year, model, security, index):
    future = ledger.days[year][index + 1:]
    reactivated = None
    for elapsed, day in enumerate(future, start=1):
        if ledger.post[year, day, model].get(security, 0) == 0:
            return {
                "first_zero_close": day,
                "observed_to": day,
                "sessions_signal_to_zero_or_censor": elapsed,
                "positive_closes_after_signal": elapsed - 1,
                "right_censored": False,
                "reactivated_before_zero": reactivated,
            }
        if reactivated is None and security in ledger.active.get((year, day), ()):
            reactivated = day
    return {
        "first_zero_close": None,
        "observed_to": ledger.days[year][-1],
        "sessions_signal_to_zero_or_censor": len(future),
        "positive_closes_after_signal": len(future),
        "right_censored": True,
        "reactivated_before_zero": reactivated,
    }


def exit_evidence(ledger, year, signal, model, security, held, index):
    key = (year, signal, model, security)
    execution = ledger.batches[year, signal]
    before = ledger.pre[year, execution, model].get(security, 0)
    after = ledger.post[year, execution, model].get(security, 0)
    order = ledger.orders.get(key)
    confirmed = order.filled if order is not None else None
    sent = order.sent if order else None
    check(before == held, key, "shares changed before the scheduled next close", "exit evidence")
    check(after == before + (confirmed or 0), key, "recorded conditional fill does not reconcile", "exit evidence")
    order_full = sent == -held
    fill_full = confirmed == -held
    if order is None:
        evidence_status = "NOT_SUBMITTED"
    elif confirmed is None:
        evidence_status = "UNKNOWN"
    else:
        evidence_status = "PRESENT"
    gate = "OK" if order_full and fill_full and after == 0 else "STOP"
    if gate == "OK":
        reason = "FULL_EXIT_CONFIRMED"
    elif order is None:
        reason = "NO_SUBMISSION_IN_ISSUED_LOG"
    elif not order_full:
        reason = "SUBMITTED_QUANTITY_NOT_FULL_SALE"
    elif confirmed is None:
        reason = "NO_OWN_FILL_RECORD_ARCHIVE_BALANCE_RETAINED"
    else:
        reason = "RECORDED_FILL_NOT_FULL_SALE"
    return {
        "year": year, "signal": signal, "next_session": execution, "model": model, "security_id": security,
        "signal_held": held, "next_pre": before, "required_change": -held, "archived_sent": sent,
        "archived_confirmed_fill": confirmed, "order_side": order.side if order else None,
        "archived_fill_status": evidence_status,
        "archived_market_outcome": "UNKNOWN",
        "full_sale_submitted": order_full, "full_sale_recorded": fill_full, "next_post": after,
        "conditional_next_session_status": gate, "reason": reason,
        **follow_residual(ledger, year, model, security, index),
    }


def audit_exits(ledger, catalog):
    transitions, evidence = [], []
    for year, signals in ledger.signals.items():
        day_rank = {day: i for i, day in enumerate(ledger.days[year])}
        for previous, signal in zip(signals, signals[1:]):
            old, new = ledger.active[year, previous], ledger.active[year, signal]
            dropped = old - new
            positive_any = set()
            candidates = []
            for security in sorted(dropped):
                for model in MODELS:
                    held = ledger.post[year, signal, model].get(security, 0)
                    if held:
                        positive_any.add(security)
                        candidates.append(exit_evidence(
                            ledger, year, signal, model, security, held, day_rank[signal],
                        ))
            evidence.extend(candidates)
            transitions.append({
                "year": year, "previous_signal": previous, "signal": signal,
                "next_session": ledger.batches[year, signal],
                "entered_set": catalog.add(new - old), "dropped_set": catalog.add(dropped),
                "dropped_count": len(dropped),
                "dropped_held_any_set": catalog.add(positive_any),
                "dropped_held_any_count": len(positive_any),
                "positive_book_security_cases": len(candidates),
                "conditional_exit_OK": sum(x["conditional_next_session_status"] == "OK" for x in candidates),
                "conditional_exit_STOP": sum(x["conditional_next_session_status"] == "STOP" for x in candidates),
            })
    return transitions, evidence


def exit_totals(rows, transitions):
    by_book = Counter(row["model"] for row in rows)
    return {
        "transitions": len(transitions),
        "transitions_with_held_drops": sum(row["dropped_held_any_count"] > 0 for row in transitions),
        "dropped_signal_security": sum(row["dropped_count"] for row in transitions),
        "dropped_held_in_at_least_one_book": sum(row["dropped_held_any_count"] for row in transitions),
        "held_book_security_cases": len(rows),
        "held_cases_by_book": {model: by_book[model] for model in MODELS},
        "submitted_full": sum(row["full_sale_submitted"] for row in rows),
        "recorded_full": sum(row["full_sale_recorded"] for row in rows),
        "absent_orders": sum(row["archived_fill_status"] == "NOT_SUBMITTED" for row in rows),
        "unknown_own_fills": sum(row["archived_fill_status"] == "UNKNOWN" for row in rows),
        "next_close_OK": sum(row["conditional_next_session_status"] == "OK" for row in rows),
        "next_close_STOP": sum(row["conditional_next_session_status"] == "STOP" for row in rows),
        "right_censored": sum(row["right_censored"] for row in rows),
        "reactivated_while_positive": sum(row["reactivated_before_zero"] is not None for row in rows),
        "longest_observed_positive_after_signal": max((row["positive_closes_after_signal"] for row in rows), default=None),
    }


def pooled(values):
    total = Counter()
    for year in YEARS:
        total.update(values[year])
    return {**{year: dict(values[year]) for year in YEARS}, "all": dict(total)}


def analyze(ledger):
    catalog = SetCatalog()
    calendar_rows, signals = [], []
    daily_counts = {year: Counter() for year in YEARS}
    signal_counts = {year: Counter() for year in YEARS}
    execution_counts = {year: Counter() for year in YEARS}
    execution_to_signal = {(year, day): signal for (year, signal), day in ledger.batches.items()}
    for demand in build_calendar(ledger.days, ledger.active):
        row, counts = observe_requirements(demand, ledger, catalog)
        year, day = demand.year, demand.date
        execution_of = execution_to_signal.get((year, day))
        calendar_rows.append(row | {"execution_of_signal": execution_of})
        daily_counts[year].update(counts)
        if execution_of is not None:
            execution_counts[year].update(counts)
        if row["signal_close"]:
            signal_counts[year].update(counts)
            signals.append({
                "year": year,
                "signal": day,
                "next_session": ledger.batches[year, day],
                "preceding_signal": demand.preceding_signal,
                "current_active_set": row["active_close_set"],
                "preceding_active_set": row["active_before_set"],
                "all_earlier_active_set": row["cumulative_before_set"],
                "all_active_through_signal_set": row["cumulative_close_set"],
                "legacy_post_set": row["legacy_post_set"],
                "legacy_post_extra_vs_active_set": row["legacy_post_extra_vs_active_set"],
                "legacy_extra_vs_cumulative_set": row["legacy_pre_or_post_extra_vs_cumulative_set"],
                "active_without_legacy_holdings_set": row["active_without_legacy_holdings_set"],
                **counts,
            })

    transitions, evidence = audit_exits(ledger, catalog)
    scope_counts = {
        scope: pooled(values)
        for scope, values in (
            ("closes", daily_counts), ("signals", signal_counts), ("following_execution_sessions", execution_counts),
        )
    }
    overall = exit_totals(evidence, transitions)
    by_year = {
        year: exit_totals([r for r in evidence if r["year"] == year], [r for r in transitions if r["year"] == year])
        for year in YEARS
    }
    ranked = sorted(
        evidence,
        key=lambda row: (-row["positive_closes_after_signal"], row["year"], row["signal"], row["security_id"], row["model"]),
    )
    gap_signals = [row for row in signals if row["legacy_post_extra_vs_active"]]
    strongest_signal = max(gap_signals, key=lambda row: row["legacy_post_extra_vs_active"], default=None)
    at_example = [
        row for row in evidence
        if strongest_signal is not None
        and (row["year"], row["signal"]) == (strongest_signal["year"], strongest_signal["signal"])
    ]
    totals = {
        "status": "OK",
        "source_commit": SOURCE,
        "scope": "US_DEVELOPMENT_R70_LEDGER",
        "load_key": ["year", "date", "security_id"],
        "raw_price_availability": "UNKNOWN",
        "market_execution_outcomes": "UNKNOWN",
        "session_calendar_rows": len(calendar_rows),
        "signal_rows": len(signals),
        "distinct_sets": len(catalog.rows),
        "key_counts": scope_counts,
        "exit_counts": {"all": overall, **by_year},
        "longest_observed_exit_episode": ranked[0] if ranked else None,
        "signal_with_most_legacy_close_extras": strongest_signal,
        "exit_at_example_signal": max(at_example, key=lambda row: row["signal_held"], default=None),
    }
    return totals, {
        "security_sets.csv": catalog.rows, "calendar.csv": calendar_rows,
        "signals.csv": signals, "transitions.csv": transitions, "exits.csv": evidence,
    }
