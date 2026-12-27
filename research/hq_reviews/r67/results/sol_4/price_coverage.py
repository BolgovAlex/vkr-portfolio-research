"""Датированная опись котировок и условий их востребованности"""

from collections import Counter, defaultdict
from datetime import date
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path


_REFERENCE = Path(__file__).resolve().parents[3] / "r58/results/sol_4/adapter.py"
_spec = spec_from_file_location("r67_static_quote_rules", _REFERENCE)
if _spec is None or _spec.loader is None:
    raise ImportError(str(_REFERENCE))
_reference = module_from_spec(_spec)
_spec.loader.exec_module(_reference)


class CoverageIssue(ValueError):
    def __init__(self, key, reason):
        super().__init__(f"{key}: {reason}")
        self.key = key
        self.reason = reason


def require(condition, key, reason):
    if not condition:
        raise CoverageIssue(key, reason)


def canonical_date(value, key):
    try:
        normalized = date.fromisoformat(value).isoformat()
    except (TypeError, ValueError) as error:
        raise CoverageIssue(key, "INVALID_DATE") from error
    require(value == normalized, key, "INVALID_DATE")
    return normalized


def index_rows(rows, fields, source):
    indexed = {}
    for row in rows:
        require(isinstance(row, dict), source, "EXPECTED_SOURCE_ROW")
        key = tuple(row.get(field) for field in fields)
        require(all(isinstance(part, str) and part.strip() for part in key), source, "INVALID_SOURCE_KEY")
        label = f"{source}/{'/'.join(key)}"
        require(key not in indexed, label, "DUPLICATE_SOURCE_KEY")
        indexed[key] = row
    return indexed


def calendar_grid(windows, sessions, universe):
    window_rows = index_rows(windows, ("signal",), "windows")
    session_rows = index_rows(sessions, ("signal", "date"), "sessions")
    universe_rows = index_rows(universe, ("signal", "security_id"), "universe")
    dates_by_window, members_by_window = defaultdict(list), defaultdict(dict)
    dates_seen = set()
    for signal, day in session_rows:
        key = f"sessions/{signal}/{day}"
        require(canonical_date(signal, key) < canonical_date(day, key), key, "SESSION_NOT_AFTER_SIGNAL")
        require(day not in dates_seen, key, "MULTIPLE_WINDOWS_FOR_DAY")
        dates_seen.add(day)
        dates_by_window[signal].append(day)
    for (signal, issue), row in universe_rows.items():
        key = f"universe/{signal}/{issue}"
        flag = row.get("active")
        require(flag in ("0", "1"), key, "INVALID_ACTIVE_FLAG")
        members_by_window[signal][issue] = flag == "1"
    required_signals = {signal for (signal,) in window_rows}
    require(required_signals and required_signals == dates_by_window.keys() == members_by_window.keys(),
            "calendar", "INCONSISTENT_SIGNALS")
    grid = []
    previously_active, prior_signal_active = set(), set()
    for (signal,), row in sorted(window_rows.items()):
        key = f"windows/{signal}"
        days = sorted(dates_by_window[signal])
        members = members_by_window[signal]
        active = {issue for issue, flag in members.items() if flag}
        require(days[0] == row.get("execution") and days[-1] == row.get("end"), key, "WINDOW_BOUNDARY_CONFLICT")
        for field, measured in (("sessions", len(days)), ("known", len(members)), ("active", len(active)),
                                ("daily_keys", len(days) * len(members))):
            require(row.get(field) == str(measured), f"{key}/{field}", "WINDOW_COUNT_CONFLICT")
        meta = {}
        for issue, flag in sorted(members.items()):
            previous = issue in previously_active
            require(flag or previous, f"universe/{signal}/{issue}", "OLD_WITHOUT_ACTIVE_HISTORY")
            meta[issue] = {
                "cohort": "ACTIVE" if flag else "OLD", "prior_active": previous,
                "reentered": flag and previous and issue not in prior_signal_active,
            }
        grid.append((signal, days, meta))
        previously_active.update(active)
        prior_signal_active = active
    require([day for _, days, _ in grid for day in days] == sorted(dates_seen),
            "calendar", "OVERLAPPING_WINDOWS")
    return grid


def ensure_no_extra(indexed, expected, source):
    extra = indexed.keys() - expected
    if extra:
        key = "/".join(min(extra))
        raise CoverageIssue(f"{source}/{key}", "SOURCE_KEY_OUTSIDE_CALENDAR_OR_UNIVERSE")


def quote_evidence(row, source, key):
    parser = _reference.mark_cents if source == "marks" else _reference.close_cents
    try:
        cents = parser(row, key)
    except _reference.MarketIssue as error:
        if row is not None and row.get("admissible") != "STOP" and error.status == "STOP":
            raise CoverageIssue(error.key, error.reason) from error
        return error.status, error.reason, None
    return "OK", "", cents


def settlement_evidence(row, day, days, index):
    try:
        release = _reference.sale_release(row, day, days, index)
    except _reference.MarketIssue as error:
        if error.status == "STOP":
            raise CoverageIssue(error.key, error.reason) from error
        return error.status, error.reason, "UNKNOWN"
    return "OK", "", release


def requires_price(stage, *, active=False, held=False, submitted=False, executed_sell=False):
    """Условия запроса цены и срока для E при известном состоянии до сессии"""
    if stage == "SIGNAL_MARK":
        return active or held
    if stage == "EXECUTION_PRICE":
        return submitted
    if stage == "OPENING_CLOSE":
        return held or submitted
    if stage == "DURING_WINDOW_CLOSE":
        return held
    if stage == "SALE_RELEASE":
        return executed_sell
    raise ValueError(f"Unknown price-dependency stage {stage}")


def gap_record(signal, day, issue, source, stage, status, reason, meta, mark_status):
    return {
        "signal": signal, "date": day, "security_id": issue, "source": source, "stage": stage,
        "status": status, "reason": reason, "cohort": meta["cohort"], "prior_active": meta["prior_active"],
        "reentered": meta["reentered"], "signal_mark_status": mark_status,
        "required_for_active_e_target": requires_price(stage, active=meta["cohort"] == "ACTIVE"),
        "required_if_position_held": requires_price(stage, held=True),
        "required_if_order_submitted": requires_price(stage, submitted=True),
        "required_if_sell_executed": requires_price(stage, executed_sell=True),
        "structural_cash_control_dependency": requires_price(stage),
    }


def _price_coverage(windows, sessions, universe, marks, closes, execution, settlements):
    grid = calendar_grid(windows, sessions, universe)
    mark_index = index_rows(marks, ("signal", "security_id"), "marks")
    close_index = index_rows(closes, ("signal", "date", "security_id"), "closes")
    execution_index = index_rows(execution, ("signal", "date", "security_id"), "execution")
    settle_index = index_rows(settlements, ("sale_date",), "settlements")
    calendar = [day for _, days, _ in grid for day in days]
    calendar_position = {day: position for position, day in enumerate(calendar)}
    mark_keys = {(signal, issue) for signal, _, members in grid for issue in members}
    close_keys = {(signal, day, issue) for signal, days, members in grid for day in days for issue in members}
    execution_keys = {(signal, days[0], issue) for signal, days, members in grid for issue in members}
    ensure_no_extra(mark_index, mark_keys, "marks")
    ensure_no_extra(close_index, close_keys, "closes")
    ensure_no_extra(execution_index, execution_keys, "execution")
    ensure_no_extra(settle_index, {(day,) for day in calendar}, "settlements")

    price_rows, gap_rows, signal_rows = [], [], []
    total = Counter()
    for signal, days, members in grid:
        mark_status = {}
        for issue, meta in members.items():
            key = signal, issue
            row = mark_index.get(key)
            label = f"marks/{signal}/{issue}"
            if row is not None:
                for field, flag in (("active", meta["cohort"] == "ACTIVE"),
                                    ("possible_prior_holding", meta["prior_active"]), ("reentered", meta["reentered"])):
                    require(row.get(field) == str(int(flag)), f"{label}/{field}", "COMPOSITION_FLAG_CONFLICT")
                require(row.get("next_session") == days[0], label, "NEXT_SESSION_CONFLICT")
            status, reason, _ = quote_evidence(row, "marks", label)
            mark_status[issue] = status
            if status != "OK":
                gap_rows.append(gap_record(signal, signal, issue, "marks", "SIGNAL_MARK", status, reason, meta, status))
        signal_rows.append({
            "signal": signal, "first_session": days[0], "known_universe": len(members),
            "active": sum(meta["cohort"] == "ACTIVE" for meta in members.values()),
            "old": sum(meta["cohort"] == "OLD" for meta in members.values()),
            "prior_active": sum(meta["prior_active"] for meta in members.values()),
            "reentered": sum(meta["reentered"] for meta in members.values()),
            "marks_admitted": sum(status == "OK" for status in mark_status.values()),
            "marks_missing": sum(status != "OK" for status in mark_status.values()),
            "active_marks_missing": sum(mark_status[issue] != "OK" and meta["cohort"] == "ACTIVE"
                                        for issue, meta in members.items()),
            "old_marks_missing": sum(mark_status[issue] != "OK" and meta["cohort"] == "OLD"
                                     for issue, meta in members.items()),
            "reentered_marks_missing": sum(mark_status[issue] != "OK" and meta["reentered"]
                                           for issue, meta in members.items()),
        })
        for day in days:
            first = day == days[0]
            count = Counter()
            for issue, meta in members.items():
                key = signal, day, issue
                close, reason, close_cents = quote_evidence(close_index.get(key), "closes", f"closes/{'/'.join(key)}")
                cohort = meta["cohort"].lower()
                count["known" if close == "OK" else "missing"] += 1
                count[f"{cohort}_{'known' if close == 'OK' else 'missing'}"] += 1
                if close != "OK":
                    stage = "OPENING_CLOSE" if first else "DURING_WINDOW_CLOSE"
                    gap_rows.append(gap_record(signal, day, issue, "closes", stage, close, reason, meta, mark_status[issue]))
                if first:
                    row = execution_index.get(key)
                    count["execution_keys"] += row is not None
                    status, reason, cents = quote_evidence(row, "execution", f"execution/{'/'.join(key)}")
                    count["execution_admitted" if status == "OK" else "execution_missing"] += 1
                    if status != "OK":
                        gap_rows.append(gap_record(signal, day, issue, "execution", "EXECUTION_PRICE",
                                                   status, reason, meta, mark_status[issue]))
                    if cents is not None and close_cents is not None:
                        require(cents == close_cents, f"execution/{'/'.join(key)}", "EXECUTION_CLOSE_CONFLICT")
            raw_settlement = settle_index.get((day,))
            settlement_status, release = "NOT_REQUIRED", "NOT_REQUIRED"
            if first:
                count["settlement_rows"] = int(raw_settlement is not None)
                settlement_status, reason, release = settlement_evidence(
                    raw_settlement, day, calendar, calendar_position[day],
                )
                if settlement_status != "OK":
                    no_issue = {"cohort": "SALE", "prior_active": False, "reentered": False}
                    gap_rows.append(gap_record(signal, day, "", "settlements", "SALE_RELEASE", settlement_status,
                                               reason, no_issue, "NOT_REQUIRED"))
            counts = {field: count[field] for field in (
                "known", "missing", "execution_keys", "settlement_rows", "active_known", "active_missing",
                "old_known", "old_missing", "execution_admitted", "execution_missing",
            )}
            price_rows.append({
                "signal": signal, "date": day, **counts, "first_session": first,
                "raw_settlement_rows": int(raw_settlement is not None),
                "settlement_status": settlement_status, "model_sale_release": release,
            })
            total.update(counts)
    close_gaps = [row for row in gap_rows if row["source"] == "closes"]
    summary = {
        "signals": len(grid), "sessions": len(price_rows), "close_keys": len(close_keys),
        **{field: total[field] for field in (
            "known", "missing", "execution_keys", "settlement_rows", "active_known", "active_missing",
            "old_known", "old_missing", "execution_admitted", "execution_missing",
        )},
        "close_missing_dates": len({row["date"] for row in close_gaps}),
        "opening_close_missing": sum(row["stage"] == "OPENING_CLOSE" for row in close_gaps),
        "later_close_missing": sum(row["stage"] == "DURING_WINDOW_CLOSE" for row in close_gaps),
        "close_missing_by_reason": dict(sorted(Counter(row["reason"] for row in close_gaps).items())),
        "marks_admitted": sum(row["marks_admitted"] for row in signal_rows),
        "marks_missing": sum(row["marks_missing"] for row in signal_rows),
        "raw_settlement_rows": len(settle_index), "structural_cash_control_quote_dependencies": 0,
        "actual_execution": "UNKNOWN", "observed_market_depth": "UNKNOWN", "actual_cash_available": "UNKNOWN",
    }
    return {
        "status": "OK", "issues": [], "summary": summary,
        "rows": {"prices.csv": price_rows, "price_gaps.csv": sorted(gap_rows, key=lambda row: (
            row["date"], row["security_id"], row["source"])), "price_signal_scope.csv": signal_rows},
    }


def price_coverage(windows, sessions, universe, marks, closes, execution, settlements):
    """Сводит цены по календарю без выбора заявки и без изменения входов"""
    try:
        return _price_coverage(windows, sessions, universe, marks, closes, execution, settlements)
    except CoverageIssue as error:
        return {"status": "STOP", "issues": [{"key": error.key, "reason": error.reason}],
                "summary": {}, "rows": {}}
