"""Статические ведомости годового реестра без портфельного перехода"""

from bisect import bisect_left
from collections import defaultdict
from datetime import date

from adapter import START, event_terms, plan_close, process, require, tape

R58 = "research/hq_reviews/r58"
R25 = "research/hq_reviews/r25"
ACTION_DIR = f"{R25}/results/terra_b/final"
EVENTS = f"{ACTION_DIR}/events.csv"


def calendar_days(left, right):
    return (date.fromisoformat(right) - date.fromisoformat(left)).days


def indexed_slices(root, common):
    grid = common.calendar()
    days = [day for closes, _ in grid.values() for day in closes]
    windows = common.read(root / R58 / "inputs/annual/windows.csv")
    require(list(grid) == [row["signal"] for row in windows], "windows", "SIGNALS_MISMATCH")
    dates_to_signal = {day: signal for signal, (closes, _) in grid.items() for day in closes}
    universe = defaultdict(list)
    for row in common.read(root / R25 / "inputs/universe.csv"):
        universe[row["signal"]].append(row)
    coverage, events = defaultdict(list), defaultdict(list)
    source_lines = {}
    for filename, slices in ((f"{ACTION_DIR}/coverage.csv", coverage), (EVENTS, events)):
        for line, row in enumerate(common.read(root / filename), start=2):
            day = row["date"]
            key = f"{day}/{row['security_id']}"
            require(day in dates_to_signal and row["signal"] == dates_to_signal[day], key, "EVENT_OR_COVERAGE_OFF_GRID")
            slices[day].append(row)
            if filename == EVENTS:
                source_lines[day, row["security_id"]] = line
    off_grid = common.read(root / ACTION_DIR / "off_grid_events.csv")
    if off_grid:
        row = off_grid[0]
        require(False, f"{row['date']}/{row['security_id']}", "R25_EVENT_OFF_GRID")
    splits = common.read(root / ACTION_DIR / "splits.csv")
    split_events = [event for group in events.values() for event in group if event["event_type"] == "splits"]
    require(splits == split_events, "splits", "BASIS_REGISTER_MISMATCH")
    daily = []
    for day in days:
        signal = dates_to_signal[day]
        expected = grid[signal][1]
        ids, _, metadata = tape(signal, day, universe[signal], coverage[day], events[day])
        require(ids == set(expected), day, "UNIVERSE_MISMATCH")
        daily.append(dict(signal=signal, date=day, **metadata,
                          no_source_row_keys=metadata["coverage_keys"] - metadata["registered_events"]))
    return windows, days, dates_to_signal, universe, coverage, events, source_lines, daily


def timing_fields(event, terms, days, session_index, signals):
    origin = event["date"]
    next_signal = plan_close(signals, origin)
    result = dict(next_signal=next_signal, origin_on_next_signal=next_signal == origin)
    if terms.status != "OK":
        return dict(**result, schedule_status="UNKNOWN_TERMS")
    planned, value = terms.planned, terms.per_share_micro
    pay = plan_close(days, planned)
    result.update(
        schedule_status="MODEL_CLOSE" if pay is not None else "AFTER_HORIZON",
        planned_date=planned, first_model_close=pay, per_share_micro=value,
        wait_calendar_days_to_plan=calendar_days(origin, planned),
        wait_calendar_days_to_model_close=calendar_days(origin, pay) if pay else None,
        wait_sessions_to_model_close=session_index[pay] - session_index[origin] if pay else None,
        rollover_calendar_days=calendar_days(planned, pay) if pay else None,
        elapsed_sessions_to_horizon=len(days) - 1 - session_index[origin] if not pay else None,
        open_at_year_end_micro_per_share=0 if pay else value,
    )
    if next_signal:
        available = value if pay and pay <= next_signal else 0
        result.update(
            carried_past_next_signal=not pay or pay > next_signal,
            cash_by_next_signal_micro_per_share=available,
            rights_at_next_signal_micro_per_share=value - available,
            advance_credit_overstatement_micro_per_share=value - available,
        )
    return result


def registry(events_by_day, universe, source_lines, days, windows):
    signals = [row["signal"] for row in windows]
    session_index = {day: n for n, day in enumerate(days)}
    active = {(row["signal"], row["security_id"]): row["active"] == "1"
              for values in universe.values() for row in values}
    result = []
    for day in days:
        for event in sorted(events_by_day[day], key=lambda row: row["security_id"]):
            sid, signal = event["security_id"], event["signal"]
            terms = event_terms(event)
            is_active = active[signal, sid]
            prior_active = max((s for s in signals if s < signal and active.get((s, sid))), default=None)
            result.append(dict(
                signal=signal, date=day, security_id=sid, symbol=event["source_symbol"],
                source_path=EVENTS, source_csv_line=source_lines[day, sid],
                source_event_type=event["event_type"], source_status=event["source_status"],
                source_usability=event["usability"], source_cash_decimal=event["cash_per_share_usd"],
                source_planned_date=event["scheduled_date"],
                source_basis_failure=event["basis_failure"], source_cash_failure=event["cash_failure"],
                source_cash_grade=event["cash_source_grade"], source_event_evidence=event["event_evidence"],
                active_at_signal=is_active, last_active_before_signal=prior_active,
                terms_status=terms.status, issue_reason=terms.reason,
                actual_payment_date="UNKNOWN", actual_payment_amount_micro="UNKNOWN", actual_spendability="UNKNOWN",
                **timing_fields(event, terms, days, session_index, signals),
            ))
    return result


def fixture(day, days, dates_to_signal, universe, coverage, events, stock, rights=()):
    signal = dates_to_signal[day]
    index = days.index(day)
    prior = days[index - 1] if index else START
    marks = {sid: 100 for sid in stock}
    cash = 100_000_000_000
    account = dict(model="H", date=prior, cash_micro=cash, unsettled=[], rights=list(rights), stock=stock,
                   marks_cents=marks, nav_micro=cash + sum(stock.values()) * 1_000_000
                   + sum(row["amount_micro"] for row in rights))
    return dict(op="rights", model="H", date=day, signal=signal, days=days, universe=universe[signal],
                coverage=coverage[day], events=events[day], account=account)


def dependencies(register, inputs):
    result = []
    for event in register:
        if event["terms_status"] == "OK":
            continue
        sid, day = event["security_id"], event["date"]
        key = f"{day}/{sid}"
        zero = process(fixture(day, *inputs, {}))
        one = process(fixture(day, *inputs, {sid: 1}))
        diag = next((row for row in zero.get("diagnostics", []) if row["key"] == key), None)
        issues = one.get("issues", [])
        require(zero["status"] == "OK" and diag and one["status"] == event["terms_status"]
                and any(row["key"] == key for row in issues), key, "LOCAL_DEPENDENCY_CHECK_FAILED")
        require(all(row["security_id"] != sid for row in zero["earned"]), key, "UNSUPPORTED_RIGHT_WAS_CREATED")
        basis = event["source_basis_failure"] == "True"
        result.append(dict(
            key=key, signal=event["signal"], date=day, security_id=sid, symbol=event["symbol"],
            register_source_line=event["source_csv_line"], active_at_signal=event["active_at_signal"],
            last_active_before_signal=event["last_active_before_signal"],
            position_scope="ACTIVE" if event["active_at_signal"] else "EXITED_UNIVERSE_POSSIBLE_RESIDUAL",
            issue=event["issue_reason"], source_status=event["source_status"],
            zero_shares_status=zero["status"], zero_shares_event_status=diag["status"],
            one_share_status=one["status"], positive_position_condition="PRETRADE_SHARES_GT_0",
            sale_on_origin="DOES_NOT_CLEAR_DEPENDENCY", prior_full_exit="NO_POSITION_DEPENDENCY_AT_ORIGIN",
            unblock="RESOLVE_BASIS_AND_DISTRIBUTION" if basis else "CONFIRM_AMOUNT_AND_PLANNED_DATE",
            effect="POSITION_BASIS_UNKNOWN" if basis else "ENTITLEMENT_AND_CASH_TIMING_UNKNOWN",
            actual_payment_date="UNKNOWN", actual_spendability="UNKNOWN",
        ))
    return result


def month_table(windows, register, daily):
    known = [r for r in register if r["terms_status"] == "OK"]
    output = []
    for window in windows:
        signal, start, end = (window[k] for k in ("signal", "execution", "end"))
        origin = [r for r in register if r["signal"] == signal]
        supported = [r for r in origin if r["terms_status"] == "OK"]
        unknown = [r for r in origin if r["terms_status"] != "OK"]
        matured = [r for r in known if r["first_model_close"] and start <= r["first_model_close"] <= end]
        opened = [r for r in known if r["date"] <= end and (not r["first_model_close"] or r["first_model_close"] > end)]
        keys = [r for r in daily if r["signal"] == signal]
        require((len(keys), sum(r["coverage_keys"] for r in keys), len(origin), len(unknown),
                 sum(r["active_at_signal"] for r in unknown)) ==
                tuple(int(window[k]) for k in ("sessions", "keys", "events", "unsupported", "active_unsupported")),
                signal, "HQ_WINDOW_COUNTS_MISMATCH")
        output.append(dict(
            month=end[:7], signal=signal, first_session=start, last_session=end,
            sessions=len(keys), coverage_keys=sum(r["coverage_keys"] for r in keys),
            registered_events=len(origin), supported=len(supported), blocked_if_held=len(unknown),
            blocked_active_if_held=sum(r["active_at_signal"] for r in unknown),
            paid_by_nearest_signal=sum(r.get("carried_past_next_signal") is False for r in supported),
            carried_across_nearest_signal=sum(r.get("carried_past_next_signal") is True for r in supported),
            no_next_signal=sum(not r["next_signal"] for r in supported),
            cash_by_nearest_signal_micro_sum_per_event=sum(r.get("cash_by_next_signal_micro_per_share", 0) for r in supported),
            premature_cash_micro_sum_per_event=sum(r.get("advance_credit_overstatement_micro_per_share", 0) for r in supported),
            model_payouts_in_month=len(matured), payout_origins_prior_to_month=sum(r["date"] < start for r in matured),
            payout_micro_sum_per_event=sum(r["per_share_micro"] for r in matured),
            known_open_at_month_end=len(opened), open_micro_sum_per_event=sum(r["per_share_micro"] for r in opened),
            actual_spendability="UNKNOWN",
        ))
    return output
