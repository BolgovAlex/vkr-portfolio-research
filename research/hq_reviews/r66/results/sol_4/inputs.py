"""Проверка закрепленных ключей, стыков и прогнозов для ценовой диагностики"""

from collections import defaultdict
import csv
from datetime import date
from decimal import Decimal, InvalidOperation
from fractions import Fraction


PANEL_FIELDS = {"signal", "security_id", "ordinal", "entry", "exit", "end", "signal_cents", "entry_usd",
                "exit_usd", "end_usd", "known_rights_usd", "sessions_seen", "missing", "status"}
FORECAST_FIELDS = {"signal", "security_id", "method", "ordinal", "q05", "q50", "q95", "last_train_exit", "status"}
EVENT_FIELDS = {"signal", "security_id", "date", "boundary", "event_type", "usability", "rate_usd"}
GAP_FIELDS = {"signal", "security_id", "date", "kind", "reason"}
METHODS = {"history": "h", "boosted_market": "b"}
SOURCE_STATUSES = {"CONDITIONAL", "UNKNOWN", "INCOMPLETE"}


class InputIssue(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(f"{key}: {reason}")
        self.status = status
        self.key = key
        self.reason = reason


def require(condition, key, reason, status="STOP"):
    if not condition:
        raise InputIssue(status, key, reason)


def read_rows(path, fields, key_fields):
    indexed = {}
    try:
        with path.open(newline="", encoding="utf-8") as source:
            reader = csv.DictReader(source)
            headers = reader.fieldnames or []
            require(len(headers) == len(set(headers)), path.name, "DUPLICATE_COLUMN")
            require(fields.issubset(headers), path.name, "MISSING_COLUMNS", "UNKNOWN")
            for row in reader:
                parts = tuple(row[field] or "" for field in key_fields)
                key = f"{path.name}/{'/'.join(parts)}"
                require(all(part and part != "UNKNOWN" for part in parts), key, "MISSING_KEY")
                require(None not in row, key, "EXTRA_FIELDS")
                require(parts not in indexed, key, "DUPLICATE_KEY")
                indexed[parts] = row
    except FileNotFoundError as error:
        raise InputIssue("UNKNOWN", path.name, "MISSING_FILE") from error
    except (OSError, UnicodeError, csv.Error) as error:
        raise InputIssue("STOP", path.name, "UNREADABLE_CSV") from error
    return indexed


def iso(value, key):
    try:
        parsed = date.fromisoformat(value).isoformat()
    except (TypeError, ValueError) as error:
        raise InputIssue("STOP", key, "INVALID_DATE") from error
    require(parsed == value, key, "INVALID_DATE")
    return parsed


def integer(value, key):
    require(isinstance(value, str) and value.isascii() and value.isdecimal(), key, "EXPECTED_INTEGER")
    return int(value)


def exact_number(raw, key):
    try:
        value = Decimal(raw)
    except (InvalidOperation, TypeError) as error:
        raise InputIssue("STOP", key, "INVALID_DECIMAL") from error
    require(value.is_finite(), key, "NONFINITE_DECIMAL")
    return Fraction(value)


def optional_price(raw, key):
    if raw == "UNKNOWN":
        return None
    value = exact_number(raw, key)
    require(value > 0, key, "NONPOSITIVE_PRICE")
    return value


def panel_record(row, signal, issue):
    key = f"panel.csv/{signal}/{issue}"
    iso(signal, f"{key}/signal")
    ordinal = integer(row["ordinal"], f"{key}/ordinal")
    entry = iso(row["entry"], f"{key}/entry")
    end = iso(row["end"], f"{key}/end")
    exit_day = None if row["exit"] == "UNKNOWN" else iso(row["exit"], f"{key}/exit")
    status = row["status"]
    require(status in SOURCE_STATUSES, f"{key}/status", "UNKNOWN_PANEL_STATUS")
    require(signal < entry <= end and (exit_day is None or end < exit_day), key, "INVALID_WINDOW_ORDER")
    require((exit_day is None) == (status == "INCOMPLETE"), key, "HORIZON_STATUS_CONFLICT")
    mark = None if row["signal_cents"] == "UNKNOWN" else integer(row["signal_cents"], f"{key}/signal_cents")
    require(mark is None or mark > 0, f"{key}/signal_cents", "NONPOSITIVE_PRICE")
    prices = {field: optional_price(row[field], f"{key}/{field}") for field in ("entry_usd", "end_usd", "exit_usd")}
    known = exact_number(row["known_rights_usd"], f"{key}/known_rights_usd")
    missing = frozenset() if row["missing"] == "NONE" else frozenset(row["missing"].split("|"))
    require(missing.issubset({"CASH", "PRICE", "BASIS"}), f"{key}/missing", "INVALID_GAP_TYPE")
    require(known >= 0, f"{key}/known_rights_usd", "NEGATIVE_KNOWN_RIGHTS")
    if status == "CONDITIONAL":
        require(not missing and prices["entry_usd"] is not None and prices["exit_usd"] is not None,
                key, "INCONSISTENT_CONDITIONAL_OUTCOME")
    if exit_day is None:
        require(prices["exit_usd"] is None, f"{key}/exit_usd", "PRICE_WITHOUT_TARGET_EXIT")
    return {"signal": signal, "security_id": issue, "ordinal": ordinal, "entry": entry, "end": end,
            "exit": exit_day, "signal_cents": mark, **prices, "known_rights_usd": known,
            "status": status, "missing": missing}


def forecast_values(row, record, method):
    key = f"forecasts.csv/{record['signal']}/{record['security_id']}/{method}"
    require(row["status"] == "PASS", key, "FORECAST_SOURCE_NOT_ADMITTED")
    require(integer(row["ordinal"], f"{key}/ordinal") == record["ordinal"], key, "FORECAST_ORDINAL_CONFLICT")
    train_exit = iso(row["last_train_exit"], f"{key}/last_train_exit")
    require(train_exit < record["signal"], f"{key}/last_train_exit", "TRAINING_REACHES_SIGNAL")
    quantiles = tuple(exact_number(row[level], f"{key}/{level}") for level in ("q05", "q50", "q95"))
    require(quantiles == tuple(sorted(quantiles)), key, "NON_MONOTONIC_QUANTILES")
    return quantiles


def check_windows(records):
    by_signal = defaultdict(list)
    for record in records.values():
        by_signal[record["signal"]].append(record)
    signals = sorted(by_signal)
    require(len(signals) == 12, "panel.csv", "EXPECTED_TWELVE_SIGNALS")
    windows = {}
    for signal, rows in by_signal.items():
        key = f"panel.csv/{signal}"
        require(sorted(row["ordinal"] for row in rows) == list(range(1, 17)), key, "EXPECTED_SIXTEEN_ORDINALS")
        dates = {(row["entry"], row["end"], row["exit"]) for row in rows}
        require(len(dates) == 1, key, "INCONSISTENT_WINDOW_DATES")
        windows[signal] = next(iter(dates))
    comparable_stitches = 0
    for previous, following in zip(signals, signals[1:]):
        _, end, exit_day = windows[previous]
        require(end == following and exit_day == windows[following][0], f"panel.csv/{previous}", "ADJACENT_WINDOW_DATE_CONFLICT")
        for record in by_signal[previous]:
            other = records.get((following, record["security_id"]))
            if other is None or record["exit_usd"] is None or other["entry_usd"] is None:
                continue
            if "BASIS" in record["missing"] or "BASIS" in other["missing"]:
                continue
            require(record["exit_usd"] == other["entry_usd"],
                    f"panel.csv/{previous}/{record['security_id']}/{exit_day}", "STITCH_PRICE_VERSION_CONFLICT")
            comparable_stitches += 1
    require(windows[signals[-1]][2] is None, f"panel.csv/{signals[-1]}", "UNAPPROVED_LAST_WINDOW_EXIT")
    return comparable_stitches


def check_coverage(records, events, gaps):
    known = defaultdict(Fraction)
    flags = defaultdict(set)
    gap_descriptions = defaultdict(list)
    for (signal, issue, when), row in events.items():
        pair = signal, issue
        key = f"events.csv/{signal}/{issue}/{when}"
        require(pair in records, key, "ORPHAN_EVENT")
        record = records[pair]
        iso(when, f"{key}/date")
        require(record["entry"] <= when <= (record["exit"] or record["end"]), key, "EVENT_OUTSIDE_WINDOW")
        boundary = "ENTRY" if when == record["entry"] else "EXIT" if when == record["exit"] else "INSIDE"
        require(row["boundary"] == boundary, key, "EVENT_BOUNDARY_CONFLICT")
        rate = None if row["rate_usd"] == "UNKNOWN" else exact_number(row["rate_usd"], f"{key}/rate_usd")
        if rate is not None:
            require(row["usability"] == "CONDITIONAL" and row["event_type"] == "dividends" and rate >= 0,
                    key, "EVENT_RATE_NOT_SUPPORTED")
            if boundary != "ENTRY":
                known[pair] += rate
        elif boundary != "ENTRY":
            require(record["status"] != "CONDITIONAL", key, "UNKNOWN_RIGHT_IN_CONDITIONAL_OUTCOME")
    for (signal, issue, when, kind), row in gaps.items():
        pair = signal, issue
        key = f"gaps.csv/{signal}/{issue}/{when}/{kind}"
        require(pair in records, key, "ORPHAN_GAP")
        record = records[pair]
        iso(when, f"{key}/date")
        require(record["entry"] <= when <= (record["exit"] or record["end"]), key, "GAP_OUTSIDE_WINDOW")
        require(kind in {"CASH", "PRICE", "BASIS"} and row["reason"], key, "INVALID_GAP_REASON")
        flags[pair].add(kind)
        gap_descriptions[pair].append({"date": when, "kind": kind, "reason": row["reason"]})
    for pair, record in records.items():
        key = f"panel.csv/{'/'.join(pair)}"
        require(known[pair] == record["known_rights_usd"], f"{key}/known_rights_usd", "EVENT_AMOUNT_MISMATCH")
        require(flags[pair] == record["missing"], f"{key}/missing", "GAP_COVERAGE_MISMATCH")
        record["gaps"] = sorted(gap_descriptions[pair], key=lambda row: (row["date"], row["kind"]))


def read_inputs(observations, forecasts):
    panel = read_rows(observations / "panel.csv", PANEL_FIELDS, ("signal", "security_id"))
    predictions = read_rows(forecasts, FORECAST_FIELDS, ("signal", "security_id", "method"))
    events = read_rows(observations / "events.csv", EVENT_FIELDS, ("signal", "security_id", "date"))
    gaps = read_rows(observations / "gaps.csv", GAP_FIELDS, ("signal", "security_id", "date", "kind"))
    records = {key: panel_record(row, *key) for key, row in panel.items()}
    stitches = check_windows(records)
    check_coverage(records, events, gaps)
    for signal, issue, method in predictions:
        require((signal, issue) in records and method in METHODS, f"forecasts.csv/{signal}/{issue}/{method}",
                "UNEXPECTED_FORECAST_KEY")
    for key, record in records.items():
        for method, name in METHODS.items():
            row = predictions.get((*key, method))
            require(row is not None, f"forecasts.csv/{'/'.join(key)}/{method}", "MISSING_FORECAST", "UNKNOWN")
            record[name] = forecast_values(row, record, method)
    return sorted(records.values(), key=lambda row: (row["signal"], row["ordinal"])), stitches
