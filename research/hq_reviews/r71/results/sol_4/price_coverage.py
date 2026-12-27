"""Карта ценовых полей и исходных статусов по календарю R71."""

from collections import Counter, defaultdict
from datetime import date

PRICE_KEY = ("signal", "date", "security_id")
PRICE_FLAGS = ("admissible", "cash_failure", "basis_failure")


def _index(rows, fields, source):
    indexed = {}
    for row in rows:
        key = tuple(row[field] for field in fields)
        if not all(key) or key in indexed:
            raise ValueError(f"{source}: пустой или повторный ключ {key}")
        indexed[key] = row
    return indexed


def _check_keys(rows, expected, source):
    actual = set(rows)
    if actual != expected:
        missing = sorted(expected - actual)[:1]
        extra = sorted(actual - expected)[:1]
        raise ValueError(f"{source}: расхождение ключей, пропуск {missing}, лишний {extra}")


def _parsed_date(value):
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError(f"Неканоническая дата {value}")
    return parsed


def _calendar(window_rows, session_rows):
    windows = list(_index(window_rows, ("signal",), "windows").values())
    if not windows:
        raise ValueError("windows: нет окон")
    session_map = _index(session_rows, ("signal", "date"), "sessions")
    sessions = defaultdict(list)
    for signal, day in session_map:
        _parsed_date(day)
        sessions[signal].append(day)
    _check_keys(sessions, {row["signal"] for row in windows}, "sessions/windows")

    previous_end = None
    for window in windows:
        signal = window["signal"]
        _parsed_date(signal)
        days = sessions[signal]
        if (
            days != sorted(days)
            or len(days) != int(window["sessions"])
            or days[0] != window["execution"]
            or days[-1] != window["end"]
            or signal >= days[0]
            or (previous_end is not None and signal != previous_end)
        ):
            raise ValueError(f"sessions: нарушен календарь окна {signal}")
        previous_end = days[-1]
    return windows, sessions


def _mark_groups(mark_rows, windows):
    indexed = _index(mark_rows, ("signal", "security_id"), "marks")
    marks = defaultdict(list)
    for (signal, _), row in indexed.items():
        marks[signal].append(row)
    _check_keys(marks, {row["signal"] for row in windows}, "marks/windows")
    for window in windows:
        signal = window["signal"]
        rows = marks[signal]
        if (
            len(rows) != int(window["known"])
            or sum(row["active"] == "1" for row in rows) != int(window["active"])
            or any(
                row["next_session"] != window["execution"]
                or row["nominal_mark_admitted"] not in ("0", "1")
                or row["active"] not in ("0", "1")
                for row in rows
            )
        ):
            raise ValueError(f"marks: расхождение состава или первой сессии {signal}")
    return marks


def _price_groups(layout, windows, sessions, marks):
    closes = _index(layout["closes"], PRICE_KEY, "closes")
    execution = _index(layout["execution"], PRICE_KEY, "execution")
    expected_close = {
        (signal, day, mark["security_id"])
        for signal, days in sessions.items()
        for day in days
        for mark in marks[signal]
    }
    expected_execution = {
        (window["signal"], window["execution"], mark["security_id"])
        for window in windows
        for mark in marks[window["signal"]]
    }
    _check_keys(closes, expected_close, "closes")
    _check_keys(execution, expected_execution, "execution")
    for key, row in closes.items():
        flags = (row["cash_failure"], row["basis_failure"])
        if (
            row["admissible"] not in ("OK", "UNKNOWN")
            or any(flag not in ("", "false", "true") for flag in flags)
            or (row["admissible"] == "OK" and "true" in flags)
        ):
            raise ValueError(f"closes: противоречивые признаки {key}")

    for key, execution_row in execution.items():
        close_row = closes[key]
        if any(execution_row[flag] != close_row[flag] for flag in PRICE_FLAGS):
            raise ValueError(f"closes/execution: разные признаки для общей цены {key}")
    return closes, execution


def _event_links(closes, events):
    for flag in ("cash_failure", "basis_failure"):
        close_keys = {key for key, row in closes.items() if row[flag] == "true"}
        event_keys = {key for key, row in events.items() if row[flag].lower() == "true"}
        _check_keys(close_keys, event_keys, f"closes/events/{flag}")


def _conditional_links(rows, closes, execution, events, sessions):
    all_days = {day for days in sessions.values() for day in days}
    last_date = max(all_days)
    attached = {}
    for key, row in _index(rows, PRICE_KEY, "conditional").items():
        close = closes.get(key)
        event = events.get(key)
        planned = row["scheduled"]
        _parsed_date(planned)
        if (
            row["scenario"] != "PLAN_CLOSE_3"
            or close is None
            or close["admissible"] != "UNKNOWN"
            or close["cash_failure"] != "true"
            or close["basis_failure"] != "false"
            or event is None
            or event["event_type"] != "dividends"
            or event["usability"] != "STOP"
            or event["scheduled_date"] not in ("", planned)
            or planned < row["date"]
        ):
            raise ValueError(f"conditional: нет согласованного закрытия, события или срока {key}")
        if planned > last_date:
            timing = "AFTER_HORIZON"
        else:
            timing = "SESSION" if planned in all_days else "NON_SESSION_WITHIN_HORIZON"
        attached[key] = {
            "signal": row["signal"],
            "date": row["date"],
            "security_id": row["security_id"],
            "scenario": row["scenario"],
            "event_type": event["event_type"],
            "event_source_status": event["source_status"],
            "event_usability": event["usability"],
            "original_scheduled_date": event["scheduled_date"],
            "conditional_scheduled_date": planned,
            "conditional_scheduled_calendar": timing,
            "close_admissible": close["admissible"],
            "execution_key": key in execution,
            "joint_price_and_right_required": True,
            "conditional_close_admission": "STOP",
        }
    return attached


def _mark_gaps(marks):
    for rows in marks.values():
        for row in rows:
            if row["nominal_mark_admitted"] == "0":
                yield {
                    "source": "marks",
                    "status": "UNKNOWN",
                    "signal": row["signal"],
                    "date": row["signal"],
                    "security_id": row["security_id"],
                    "reason": row["mark_status"],
                    "cash_failure": "",
                    "basis_failure": "",
                    "active_on_signal": row["active"],
                    "conditional_scenario": "",
                    "first_close_shared": False,
                }


def _price_gaps(source, indexed, execution, conditional, active):
    for key, row in indexed.items():
        if row["admissible"] != "UNKNOWN":
            continue
        cash = row["cash_failure"]
        basis = row["basis_failure"]
        reasons = [flag for flag in ("cash_failure", "basis_failure") if row[flag] == "true"]
        if reasons:
            reason = "+".join(reasons)
        else:
            reason = "flags_missing" if "" in (cash, basis) else "unknown_nominal_close"
        yield {
            "source": source,
            "status": row["admissible"],
            "signal": row["signal"],
            "date": row["date"],
            "security_id": row["security_id"],
            "reason": reason,
            "cash_failure": cash,
            "basis_failure": basis,
            "active_on_signal": active[key[0], key[2]],
            "conditional_scenario": conditional[key]["scenario"] if key in conditional else "",
            "first_close_shared": key in execution,
        }


def coverage(layout):
    """Сверяет выданные ключи и возвращает таблицы без чисел цен и выплат."""
    windows, sessions = _calendar(layout["windows"], layout["sessions"])
    marks = _mark_groups(layout["marks"], windows)
    closes, execution = _price_groups(layout, windows, sessions, marks)
    events = _index(layout["events"], PRICE_KEY, "events")
    _event_links(closes, events)
    conditional = _conditional_links(layout["conditional"], closes, execution, events, sessions)
    active = {(signal, row["security_id"]): row["active"] for signal, rows in marks.items() for row in rows}
    gaps = [
        *_mark_gaps(marks),
        *_price_gaps("closes", closes, execution, conditional, active),
        *_price_gaps("execution", execution, execution, conditional, active),
    ]

    unknown = Counter((row["signal"], row["source"]) for row in gaps)
    conditional_count = Counter(row["signal"] for row in conditional.values())
    conditional_after = Counter(
        row["signal"] for row in conditional.values() if row["conditional_scheduled_calendar"] == "AFTER_HORIZON"
    )
    coverage_rows = []
    for window in windows:
        signal = window["signal"]
        mark_count = len(marks[signal])
        close_count = len(sessions[signal]) * mark_count
        if close_count != int(window["daily_keys"]):
            raise ValueError(f"closes: число ключей не совпало с windows {signal}")
        coverage_rows.append({
            "signal": signal,
            "first_execution": window["execution"],
            "end": window["end"],
            "sessions": len(sessions[signal]),
            "marks_role": "SIGNAL_CLOSE",
            "marks_keys": mark_count,
            "marks_unknown": unknown[signal, "marks"],
            "marks_strict_unknown": sum(row["strict_status"] == "UNKNOWN" for row in marks[signal]),
            "closes_role": "SESSION_CLOSE",
            "closes_keys": close_count,
            "closes_unknown": unknown[signal, "closes"],
            "execution_role": "FIRST_LIMIT_CHECK_SAME_CLOSE",
            "execution_keys": mark_count,
            "execution_unknown": unknown[signal, "execution"],
            "first_close_shared_keys": mark_count,
            "first_close_availability_matches": mark_count,
            "conditional_role": "COUPLED_DIVIDEND_AND_CLOSE",
            "conditional_keys": conditional_count[signal],
            "conditional_after_horizon": conditional_after[signal],
        })
    totals = {
        name: sum(row[name] for row in coverage_rows)
        for name in (
            "sessions", "marks_keys", "marks_unknown", "marks_strict_unknown", "closes_keys", "closes_unknown",
            "execution_keys", "execution_unknown", "first_close_shared_keys", "first_close_availability_matches",
            "conditional_keys", "conditional_after_horizon",
        )
    }
    return {
        "summary": {
            "windows": len(windows),
            **totals,
            "closes_unknown_by_reason": dict(sorted(Counter(
                row["reason"] for row in gaps if row["source"] == "closes"
            ).items())),
            "key_consistency": "OK",
            "market_execution": "UNKNOWN",
            "market_run": "STOP",
        },
        "rows": {
            "coverage.csv": coverage_rows,
            "coverage_gaps.csv": sorted(gaps, key=lambda row: (row["date"], row["source"], row["security_id"])),
            "conditional_links.csv": [conditional[key] for key in sorted(conditional)],
        },
    }
