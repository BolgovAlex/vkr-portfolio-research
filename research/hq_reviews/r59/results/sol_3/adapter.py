"""Подготовка датированного среза прав R59 для R58.1"""

import hashlib
import json
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import NamedTuple

PATHS = ("nominal", "zero")
END = "2020-12-30"


class ActionError(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(f"{status} {key} {reason}")
        self.status = status
        self.issue = {"key": key, "reason": reason}


def require(condition, key, reason, status="STOP"):
    if not condition:
        raise ActionError(status, key, reason)


def iso(value, key):
    try:
        normalized = date.fromisoformat(value).isoformat()
    except (ValueError, TypeError) as err:
        raise ActionError("STOP", key, "INVALID_DATE") from err
    require(normalized == value, key, "INVALID_DATE")
    return value


def digest(value):
    serialized = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(serialized).hexdigest()


def cash_micro(value, key):
    require(isinstance(value, str), key, "INVALID_DIVIDEND_VALUE")
    try:
        amount = Decimal(value)
    except InvalidOperation as err:
        raise ActionError("STOP", key, "INVALID_DIVIDEND_VALUE") from err
    require(amount.is_finite() and amount >= 0, key, "INVALID_DIVIDEND_VALUE")
    numerator, denominator = amount.as_integer_ratio()
    micro, remainder = divmod(numerator * 1_000_000, denominator)
    require(remainder == 0, key, "SUB_MICRO_DIVIDEND_AMOUNT")
    return micro


def row_key(signal, day, sid):
    return f"{signal}/{day}/{sid}"


class Terms(NamedTuple):
    status: str
    reason: str
    planned: str | None = None
    per_share_micro: int | None = None


def assess_event(row, key):
    """Сохраняет зависимые пробелы, проверяет заявленные известные условия"""
    for flag in ("basis_failure", "cash_failure"):
        require(row.get(flag) in ("True", "False"), key, f"INVALID_EVENT_FLAG/{flag}")
    if row["basis_failure"] == "True" or row.get("event_type") == "splits":
        return Terms("STOP", "UNRESOLVED_BASIS")
    if (row.get("event_type") != "dividends" or row.get("usability") != "CONDITIONAL"
            or row.get("source_status") != "cash_amount_and_payable_supported" or row["cash_failure"] == "True"):
        return Terms("STOP", "UNSUPPORTED_EVENT_TERMS")
    plan, amount = row.get("scheduled_date"), row.get("cash_per_share_usd")
    if not plan or not amount:
        return Terms("UNKNOWN", "MISSING_DIVIDEND_TERMS")
    require(iso(plan, key) >= row["date"], key, "PAY_PLAN_BEFORE_ORIGIN")
    micro = cash_micro(amount, key)
    raw_amount = row.get("source_cash_usd")
    if raw_amount:
        require(micro == cash_micro(raw_amount, key), key, "CONFLICTING_SUPPORTED_AMOUNTS")
    return Terms("OK", "", plan, micro)


def index_slice(request, group, signal, day, universe=None):
    missing = f"{signal}/{day}/{group}"
    require(group in request, missing, "MISSING_SOURCE", "UNKNOWN")
    rows = request[group]
    require(isinstance(rows, list), missing, "EXPECTED_ROW_LIST")
    result = {}
    for row in rows:
        require(isinstance(row, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in row.items()),
                missing, "EXPECTED_STRING_ROW")
        sid = row.get("security_id")
        key = row_key(signal, day, sid)
        require(bool(sid) and row.get("signal") == signal, key, f"KEY_OUTSIDE_SLICE/{group}")
        if universe is None:
            require(row.get("active") in ("0", "1"), key, "INVALID_UNIVERSE_ROW")
        else:
            require(sid in universe and row.get("date") == day, key, f"KEY_OUTSIDE_SLICE/{group}")
        require(sid not in result, key, f"DUPLICATE_KEY/{group}")
        result[sid] = row
    return result


def prepare(request):
    require(isinstance(request, dict) and request.get("op") == "actions", "op", "EXPECTED_ACTIONS")
    path = request.get("path")
    require(path in PATHS, "path", "UNKNOWN_PATH")
    signal = iso(request.get("signal"), "signal")
    day = iso(request.get("date"), "date")
    require(signal < day <= END, f"{signal}/{day}", "SESSION_OUTSIDE_WINDOW")
    universe = index_slice(request, "universe", signal, day)
    require(bool(universe), f"{signal}/{day}/universe", "MISSING_UNIVERSE", "UNKNOWN")
    coverage = index_slice(request, "coverage", signal, day, universe)
    events = index_slice(request, "events", signal, day, universe)
    diagnostics = []
    for sid in sorted(universe):
        key = row_key(signal, day, sid)
        require(sid in coverage, key, "MISSING_COVERAGE", "UNKNOWN")
        count, observation = ("1", "REPORTED") if sid in events else ("0", "NO_SOURCE_ROW")
        observed = coverage[sid]
        require(observed.get("event_rows") == count and observed.get("source_observation") == observation,
                key, "COVERAGE_EVENT_MISMATCH")
        if sid not in events:
            continue
        terms = assess_event(events[sid], key)
        if terms.status != "OK":
            diagnostics.append(dict(key=key, reason=terms.reason, status="UNKNOWN",
                                    if_positive_position=terms.status, active_at_signal=universe[sid]["active"] == "1"))
        elif terms.planned > END:
            diagnostics.append(dict(key=key, reason="PLAN_AFTER_HORIZON", status="UNKNOWN",
                                    planned=terms.planned, field="first_model_close"))
    actions = {name: [dict(by_id[sid]) for sid in sorted(by_id)]
               for name, by_id in (("universe", universe), ("coverage", coverage), ("events", events))}
    compatibility = {"universe": sorted(universe), "date": day, "events": actions["events"]}
    return dict(status="OK", actions=actions, diagnostics=diagnostics,
                coverage_sha256=digest(compatibility), slice_sha256=digest(actions),
                actual_payment="UNKNOWN", actual_spendability="UNKNOWN")


def process(request):
    """Подготавливает одни и те же исходные строки по каждому независимому пути"""
    try:
        return prepare(request)
    except ActionError as error:
        return {"status": error.status, "issues": [error.issue]}
