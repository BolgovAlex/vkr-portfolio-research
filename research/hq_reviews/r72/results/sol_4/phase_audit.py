"""Проверка пересечений фаз и физически обрезанных срезов цен"""

import csv
import hashlib
import io
import json
from collections import Counter, defaultdict

from adapter import process


PHASES = ("signal", "close", "execution")
REGIMES = ("source", "0", "1", "2")
DATE_KEY = ("signal", "date", "security_id")
PRICE_KEY = ("phase", *DATE_KEY)


def _key(row, columns):
    return tuple(row[column] for column in columns)


def _group(rows, columns):
    grouped = defaultdict(list)
    for row in rows:
        grouped[_key(row, columns)].append(row)
    return grouped


def _unique(rows, columns):
    grouped = _group(rows, columns)
    repeated = next((key for key, items in grouped.items() if len(items) != 1), None)
    if repeated is not None:
        raise ValueError(f"Дублированный ключ календаря или описи {repeated}")
    return {key: items[0] for key, items in grouped.items()}


def _digest(rows):
    data = json.dumps(rows, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode("ascii")).hexdigest()


def _calendar(layout):
    windows = list(_unique(layout["windows"], ("signal",)).values())
    by_signal = _group(layout["sessions"], ("signal",))
    dates = set()
    for i, row in enumerate(windows):
        signal = row["signal"]
        days = [r["date"] for r in by_signal.pop((signal,), [])]
        if (not days or days != sorted(set(days)) or dates.intersection(days)
                or len(days) != int(row["sessions"]) or signal >= days[0]
                or days[0] != row["execution"] or days[-1] != row["end"]
                or (i > 0 and signal != windows[i - 1]["end"])):
            raise ValueError(f"Противоречивый календарь фаз {signal}")
        dates.update(days)
    if not windows or by_signal:
        raise ValueError("Нет согласованной описи окон и сессий")
    return windows, dates


def _expected(layout, windows):
    by_window = {row["signal"]: row for row in windows}
    by_day = {(row["signal"], row["date"]) for row in layout["sessions"]}
    expected = {}
    for (signal, security), row in _unique(layout["marks"], ("signal", "security_id")).items():
        admitted = row["nominal_mark_admitted"]
        if signal not in by_window or admitted not in {"0", "1"}:
            raise ValueError(f"Недопустимый статус отметки {signal}/{security}")
        expected["signal", signal, signal, security] = "OK" if admitted == "1" else "UNKNOWN"
    for phase, table in (("close", "closes"), ("execution", "execution")):
        for key, row in _unique(layout[table], DATE_KEY).items():
            signal, day, _ = key
            status = row["admissible"]
            if (status not in {"OK", "UNKNOWN"} or (signal, day) not in by_day
                    or (phase == "execution" and day != by_window[signal]["execution"])):
                raise ValueError(f"Недопустимый статус закрытия {phase}/{key}")
            expected[(phase, *key)] = status
    return expected


def _stop_all(reason, status="STOP"):
    return {mode: {"status": status, "reason": reason} for mode in REGIMES}


def _resolve(key, expected, projections, scales):
    phase, signal, day, security = key
    rows = projections.get(key, [])
    if not rows:
        return _stop_all("MISSING_PRICE_PROJECTION", "UNKNOWN")
    if len(rows) != 1:
        return _stop_all("DUPLICATE_PRICE_PROJECTION")
    row, = rows
    if row["status"] != expected:
        return _stop_all("STATUS_CONFLICT_WITH_LAYOUT")
    replies = {}
    for regime in REGIMES:
        levels = scales.get((regime, day), [])
        if regime != "source" and len(levels) != 1:
            status = "STOP" if levels else "UNKNOWN"
            reason = "DUPLICATE_SCALE" if levels else "MISSING_SCALE"
            replies[regime] = {"status": status, "reason": reason}
            continue
        scale = "1" if regime == "source" else levels[0]["scale"]
        replies[regime] = process({
            "op": "pick",
            "phase": phase,
            "signal": signal,
            "date": day,
            "security_id": security,
            "regime": regime,
            "scale": scale,
            "row": dict(row),
        })
    return replies


def _state(replies, expected):
    statuses = {reply["status"] for reply in replies.values()}
    if "STOP" in statuses:
        return "STOP"
    if statuses == {"OK"}:
        return "OK"
    if expected == "UNKNOWN" and statuses == {"UNKNOWN"}:
        return "UNKNOWN"
    return "INSUFFICIENT_EVIDENCE"


def _known_missing(replies):
    return any(reply.get("reason") in {"MISSING_PRICE_PROJECTION", "MISSING_SCALE"} for reply in replies.values())


def _intersections(left_keys, right_keys, left_phase, right_phase, window, resolved, expected):
    left = {(key[2], key[3]): key for key in left_keys}
    right = {(key[2], key[3]): key for key in right_keys}
    result = []
    for day, security in sorted(left.keys() & right.keys()):
        lkey, rkey = left[day, security], right[day, security]
        l, r = resolved[lkey], resolved[rkey]
        left_status, right_status = _state(l, expected[lkey]), _state(r, expected[rkey])
        if "STOP" in (left_status, right_status):
            status, reason = "STOP", "PHASE_PICK_CONFLICT"
        elif _known_missing(l) or _known_missing(r) or "INSUFFICIENT_EVIDENCE" in (left_status, right_status):
            status, reason = "UNKNOWN", "PHASE_INPUT_MISSING"
        elif left_status != right_status:
            status, reason = "STOP", "PHASE_AVAILABILITY_CONFLICT"
        elif left_status == "UNKNOWN":
            status, reason = "UNKNOWN", "BOTH_PRICE_FIELDS_UNKNOWN"
        elif any(l[mode]["cents"] != r[mode]["cents"] for mode in REGIMES):
            status, reason = "STOP", "PHASE_VALUE_CONFLICT"
        else:
            status, reason = "OK", ""
        result.append({
            "window_signal": window,
            "date": day,
            "security_id": security,
            "left_phase": left_phase,
            "left_signal": lkey[1],
            "right_phase": right_phase,
            "right_signal": rkey[1],
            "left_status": left_status,
            "right_status": right_status,
            "status": status,
            "reason": reason,
        })
    return result, len(left.keys() - right.keys()), len(right.keys() - left.keys())


def _physical_prefix(rows, through):
    selected = [row for row in rows if row["date"] <= through]
    if not selected:
        return []
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=tuple(selected[0]))
    writer.writeheader()
    writer.writerows(selected)
    stream.seek(0)
    return list(csv.DictReader(stream))


def _prefix_check(price_rows, scale_rows, expected_now, full_now, signal, day, scope):
    # На каждом срезе индексы строятся из отдельных CSV-потоков без будущих строк
    if any(key[2] != day for key in expected_now):
        raise ValueError(f"За пределами датированного запроса {day}")
    price_prefix = _physical_prefix(price_rows, day)
    scale_prefix = _physical_prefix(scale_rows, day)
    projected = _group(price_prefix, PRICE_KEY)
    factors = _group(scale_prefix, ("regime", "date"))
    picks = {key: _resolve(key, status, projected, factors) for key, status in expected_now.items()}
    statuses = Counter(reply["status"] for modes in picks.values() for reply in modes.values())
    mismatches = sum(picks[key][mode] != full_now[key][mode] for key in picks for mode in REGIMES)
    missing = sum(_known_missing(modes) for modes in picks.values())
    future = price_prefix + scale_prefix
    contained = all(row["date"] <= day for row in future)
    return {
        "signal": signal,
        "through": day,
        "scope": scope,
        "price_prefix_rows": len(price_prefix),
        "scale_prefix_rows": len(scale_prefix),
        "price_prefix_sha256": _digest(price_prefix),
        "scale_prefix_sha256": _digest(scale_prefix),
        "latest_price_date": max((row["date"] for row in price_prefix), default=""),
        "latest_scale_date": max((row["date"] for row in scale_prefix), default=""),
        "requested_keys": len(picks),
        "pick_checks": len(picks) * len(REGIMES),
        "pick_ok": statuses["OK"],
        "pick_unknown": statuses["UNKNOWN"],
        "pick_stop": statuses["STOP"],
        "missing_keys": missing,
        "mismatched_to_full": mismatches,
        "status": "STOP" if mismatches or statuses["STOP"] or not contained else "UNKNOWN" if missing else "OK",
    }


def _proposals(layout, projections, resolved, calendar):
    declared = _unique(layout["conditional"], DATE_KEY)
    events = _group(layout["events"], DATE_KEY)
    keys = set(declared) | {key[1:] for key in projections if key[0] == "conditional_close"}
    rows = []
    for key in sorted(keys):
        signal, day, security = key
        candidates = projections.get(("conditional_close", *key), [])
        descriptor = declared.get(key)
        planned = descriptor["scheduled"] if descriptor else ""
        event_count = len([
            row for row in events.get(key, [])
            if row["event_type"] == "dividends" and row["cash_failure"].lower() == "true"
        ])
        base = resolved.get(("close", *key))
        certified = (
            descriptor is not None and descriptor["scenario"] == "PLAN_CLOSE_3"
            and planned >= day and event_count == 1 and len(candidates) == 1
            and candidates[0]["status"] == "SCENARIO_ONLY" and base is not None
            and not _known_missing(base) and all(reply["status"] == "UNKNOWN" for reply in base.values())
        )
        ordinary = process({
            "op": "pick", "phase": "conditional_close", "signal": signal, "date": day,
            "security_id": security, "regime": "source", "scale": "1",
            "row": dict(candidates[0]) if len(candidates) == 1 else None,
        })
        rows.append({
            "signal": signal,
            "date": day,
            "security_id": security,
            "scenario": descriptor["scenario"] if descriptor else "",
            "event_count": event_count,
            "planned": planned,
            "planned_inside_calendar": planned in calendar,
            "base_price_status": _state(base, "UNKNOWN") if base is not None else "UNKNOWN",
            "proposal_status": "SCENARIO_ONLY" if certified and ordinary["status"] == "STOP" else "STOP",
            "ordinary_pick_status": ordinary["status"],
            "activation": "NOT_GRANTED",
            "original_fingerprints": "HQ_ADMISSION_ONLY",
        })
    return rows


def _projection_issues(projections, expected, resolved):
    rows = []
    for key in sorted(projections.keys() - expected.keys()):
        if key[0] != "conditional_close":
            rows.append(dict(zip(PRICE_KEY, key), regime="", status="STOP", reason="UNLISTED_PRICE_PROJECTION"))
    for key, values in resolved.items():
        for regime, reply in values.items():
            status = reply["status"]
            if status == "STOP" or status != expected[key] or _known_missing({regime: reply}):
                rows.append(dict(zip(PRICE_KEY, key), regime=regime, status=status,
                                 reason=reply.get("reason", "UNEXPECTED_PICK_STATUS")))
    return rows


def _overlap_counts(rows, label, left_only, right_only):
    statuses = Counter(row["status"] for row in rows)
    return {
        f"{label}_shared": len(rows),
        f"{label}_known": statuses["OK"],
        f"{label}_unknown": statuses["UNKNOWN"],
        f"{label}_both_unknown": sum(row["reason"] == "BOTH_PRICE_FIELDS_UNKNOWN" for row in rows),
        f"{label}_conflicts": statuses["STOP"],
        f"{label}_left_only": left_only,
        f"{label}_right_only": right_only,
    }


def phase_audit(price_rows, scale_rows, layout):
    """Сверяет ключи окон и выбор одной фазы без состояния счета"""
    source_hash = _digest([price_rows, scale_rows, layout])
    windows, calendar = _calendar(layout)
    expected = _expected(layout, windows)
    projected = _group(price_rows, PRICE_KEY)
    factors = _group(scale_rows, ("regime", "date"))
    resolved = {key: _resolve(key, status, projected, factors) for key, status in expected.items()}
    issues = _projection_issues(projected, expected, resolved)
    proposals = _proposals(layout, projected, resolved, calendar)

    by_window = defaultdict(list)
    for key in expected:
        by_window[key[1], key[0]].append(key)
    coverage, intersections, prefixes = [], [], []
    for i, window in enumerate(windows):
        signal, execution = window["signal"], window["execution"]
        signals = by_window[signal, "signal"]
        closes = by_window[signal, "close"]
        executions = by_window[signal, "execution"]
        prior = by_window[windows[i - 1]["signal"], "close"] if i else []
        prior_close = [key for key in prior if key[2] == signal]
        first_close = [key for key in closes if key[2] == execution]
        cross_signal, signal_only, prior_only = _intersections(
            signals, prior_close, "signal", "close", signal, resolved, expected
        )
        cross_execution, execution_only, first_only = _intersections(
            executions, first_close, "execution", "close", signal, resolved, expected
        )
        intersections.extend(cross_signal)
        intersections.extend(cross_execution)
        limits = (("SIGNAL", signal, signals), ("NEXT_CLOSE", execution, first_close + executions))
        first, second = (
            _prefix_check(price_rows, scale_rows, {key: expected[key] for key in keys},
                          {key: resolved[key] for key in keys}, signal, day, scope)
            for scope, day, keys in limits
        )
        prefixes.extend((first, second))
        window_issues = [r for r in issues if r["signal"] == signal]
        window_conflicts = sum(r["status"] == "STOP" for r in (*window_issues, *cross_signal, *cross_execution))
        missing = any(r["status"] == "UNKNOWN" for r in window_issues)
        status = "STOP" if window_conflicts else "UNKNOWN" if missing else "OK"
        row = {
            "signal": signal,
            "first_execution": execution,
            "end": window["end"],
            "sessions": int(window["sessions"]),
            "signal_keys": len(signals),
            "close_keys": len(closes),
            "execution_keys": len(executions),
            "signal_unknown": sum(expected[key] == "UNKNOWN" for key in signals),
            "close_unknown": sum(expected[key] == "UNKNOWN" for key in closes),
            "execution_unknown": sum(expected[key] == "UNKNOWN" for key in executions),
            **_overlap_counts(cross_signal, "signal_close", signal_only, prior_only),
            **_overlap_counts(cross_execution, "execution_close", execution_only, first_only),
            "conditional_proposals": sum(r["signal"] == signal for r in proposals),
            "projection_conflicts": len({tuple(r[k] for k in PRICE_KEY) for r in window_issues if r["status"] == "STOP"}),
            "projection_missing": len({tuple(r[k] for k in PRICE_KEY) for r in window_issues if r["status"] == "UNKNOWN"}),
            "phase_check": status,
            "signal_prefix": first["status"],
            "next_close_prefix": second["status"],
        }
        coverage.append(row)

    overlap_fields = (
        "signal_close_shared", "signal_close_known", "signal_close_unknown", "signal_close_both_unknown",
        "signal_close_conflicts", "execution_close_shared", "execution_close_known", "execution_close_unknown",
        "execution_close_both_unknown", "execution_close_conflicts",
    )
    summary = {
        "windows": len(windows),
        "sessions": len(calendar),
        **{field: sum(row[field] for row in coverage) for field in overlap_fields},
        "prefix_checks": len(prefixes),
        "prefix_ok": sum(row["status"] == "OK" for row in prefixes),
        "prefix_pick_checks": sum(row["pick_checks"] for row in prefixes),
        "projection_conflicts": len({tuple(r[k] for k in PRICE_KEY) for r in issues if r["status"] == "STOP"}),
        "projection_missing": len({tuple(r[k] for k in PRICE_KEY) for r in issues if r["status"] == "UNKNOWN"}),
        "conditional_proposals": sum(row["proposal_status"] == "SCENARIO_ONLY" for row in proposals),
        "ordinary_conditional_stops": sum(row["ordinary_pick_status"] == "STOP" for row in proposals),
        "inputs_unchanged": source_hash == _digest([price_rows, scale_rows, layout]),
    }
    tables = {"coverage.csv": coverage, "phase_intersections.csv": intersections,
              "prefix_isolation.csv": prefixes, "conditional_proposals.csv": proposals}
    if issues:
        tables["phase_issues.csv"] = issues
    return {"summary": summary, "rows": tables}
