"""Условия зависимости от пропусков в ценах R25"""

from adapter import MarketIssue, close_cents, mark_cents

ACTIVE, OLD = "ACTIVE", "OLD"


def quote_result(parse, row, key):
    try:
        return parse(row, key), ""
    except MarketIssue as error:
        if error.status != "UNKNOWN":
            raise
        return None, error.reason


def repairs(close_issue, execution_issue, mark_issue, close_source):
    tasks = []
    if close_issue:
        reason = close_source.get("reason", "") if close_source else ""
        if "CASH_FAILURE" in reason:
            tasks.append("RESOLVE_CASH_EVENT")
        if "BASIS_FAILURE" in reason:
            tasks.append("RESOLVE_SHARE_BASIS")
        tasks.append("ADMIT_NOMINAL_CLOSE")
    if execution_issue:
        tasks.append("ADMIT_EXECUTION_CLOSE")
    if mark_issue:
        tasks.append("ADMIT_SIGNAL_MARK")
    return "|".join(tasks)


def action_metadata(coverage, events, key):
    observation = coverage.get(key)
    exact_events = events.get(key, [])
    count = observation["event_rows"] if observation is not None else ""
    if observation is not None and count != str(len(exact_events)):
        raise MarketIssue("STOP", "/".join(key), "CONFLICTING_R25_EVENT_COUNT")
    return {
        "r25_event_observation": observation["source_observation"] if observation is not None else "UNKNOWN",
        "r25_event_rows": count,
        "r25_event_type": "|".join(sorted({row["event_type"] for row in exact_events})),
        "r25_event_source_status": "|".join(sorted({row["source_status"] for row in exact_events})),
        "r25_event_usability": "|".join(sorted({row["usability"] for row in exact_events})),
    }


def first_dependency(rows):
    return min(rows, key=lambda row: (row["first_possible_date"], row["security_id"], row["signal"]), default={})


def window_summary(signal, dates, ids, active_count, gaps):
    active = [row for row in gaps if row["cohort"] == ACTIVE]
    old = [row for row in gaps if row["cohort"] == OLD]
    first_active = first_dependency(active)
    first_old = first_dependency(old)
    active_keys = len(dates) * active_count
    old_keys = len(dates) * (len(ids) - active_count)
    active_close_unknown = sum(bool(row["close_issue"]) for row in active)
    old_close_unknown = sum(bool(row["close_issue"]) for row in old)
    return {
        "signal": signal, "execution": dates[0], "end": dates[-1], "sessions": len(dates),
        "active_daily_keys": active_keys, "old_daily_keys": old_keys,
        "active_close_known": active_keys - active_close_unknown,
        "old_close_known": old_keys - old_close_unknown,
        "active_close_unknown": active_close_unknown, "old_close_unknown": old_close_unknown,
        "execution_unknown": sum(bool(row["execution_issue"]) for row in gaps),
        "signal_mark_unknown": sum(bool(row["signal_mark_issue"]) for row in gaps),
        "repair_keys": len(gaps), "r25_event_match_keys": sum(bool(row["r25_event_type"]) for row in gaps),
        "first_active_possible_date": first_active.get("first_possible_date", ""),
        "first_active_security_id": first_active.get("security_id", ""),
        "first_old_possible_date": first_old.get("first_possible_date", ""),
        "first_old_security_id": first_old.get("security_id", ""),
    }


def gap_tables(grid, universe, marks, closes, execution, coverage, events):
    """Одна строка на ключ окна с отдельными причинами по источникам"""
    all_gaps = []
    windows = []
    for signal, (dates, ids) in grid.items():
        active_count = sum(universe[signal, issue]["active"] == "1" for issue in ids)
        gaps = []
        for date in dates:
            first = date == dates[0]
            for issue in ids:
                key = signal, date, issue
                key_text = "/".join(key)
                active = universe[signal, issue]["active"] == "1"
                close_source = closes.get(key)
                close, close_issue = quote_result(close_cents, close_source, key_text)
                execution_issue = mark_issue = ""
                if first:
                    execution_price, execution_issue = quote_result(close_cents, execution.get(key), key_text)
                    _, mark_issue = quote_result(mark_cents, marks.get((signal, issue)), f"{signal}/{issue}")
                    if close is not None and execution_price is not None and close != execution_price:
                        raise MarketIssue("STOP", key_text, "EXECUTION_CLOSE_CONFLICT")
                if not any((close_issue, execution_issue, mark_issue)):
                    continue
                blocked_today = "|".join(source for source, problem in (
                    ("CLOSE", close_issue), ("EXECUTION", execution_issue),
                ) if problem)
                gaps.append({
                    "signal": signal, "date": date, "security_id": issue,
                    "cohort": ACTIVE if active else OLD, "first_session": int(first),
                    "status": "UNKNOWN", "first_possible_date": signal if mark_issue else date,
                    "first_source": "SIGNAL_MARK" if mark_issue else blocked_today,
                    "close_issue": close_issue, "execution_issue": execution_issue,
                    "signal_mark_issue": mark_issue,
                    "close_if_held_before": int(bool(close_issue)),
                    "close_if_nonzero_order": int(first and bool(close_issue)),
                    "execution_if_nonzero_order": int(bool(execution_issue)),
                    "signal_mark_if_held": int(bool(mark_issue)),
                    "signal_mark_if_active": int(active and bool(mark_issue)),
                    **action_metadata(coverage, events, key),
                    "required_repairs": repairs(close_issue, execution_issue, mark_issue, close_source),
                })
        windows.append(window_summary(signal, dates, ids, active_count, gaps))
        all_gaps.extend(gaps)

    first_rows = []
    for cohort in (ACTIVE, OLD):
        rows = [row for row in all_gaps if row["cohort"] == cohort]
        first = first_dependency(rows)
        first_rows.append({
            "cohort": cohort, "repair_keys": len(rows),
            "first_possible_date": first.get("first_possible_date", ""),
            "signal": first.get("signal", ""), "session_date": first.get("date", ""),
            "security_id": first.get("security_id", ""), "source": first.get("first_source", ""),
            "status": "UNKNOWN" if first else "OK",
            "close_if_held_before": first.get("close_if_held_before", ""),
            "close_if_nonzero_order": first.get("close_if_nonzero_order", ""),
            "execution_if_nonzero_order": first.get("execution_if_nonzero_order", ""),
            "signal_mark_if_held": first.get("signal_mark_if_held", ""),
            "signal_mark_if_active": first.get("signal_mark_if_active", ""),
            "required_repairs": first.get("required_repairs", ""),
        })
    return {"gaps.csv": all_gaps, "gaps_by_window.csv": windows, "first_dependencies.csv": first_rows}
