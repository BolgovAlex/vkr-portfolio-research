#!/usr/bin/env python3
"""Evaluate fixed orders against signal-specific conditional closes."""

import csv
import json
import sys
from collections import defaultdict
from datetime import date, datetime, time, timezone
from fractions import Fraction
from pathlib import Path


KEY = ("model", "signal", "execution", "security_id")
ORDER_FIELDS = KEY + ("held_at_signal", "signed_order", "signal_mark_usd", "order_limit_usd")
MARK_FIELDS = ("signal", "security_id", "active", "signal_at_utc", "next_session", "mark_usd")
CLOSE_FIELDS = ("date", "security_id", "close_usd", "status")
FILL_FIELDS = KEY + ("archived_fill", "fill_price_usd")
DIAGNOSTIC_FIELDS = KEY + ("status", "reason", "close_usd")
CONDITIONAL_STATUS = "conditional_nominal_vendor_close"


class Problem(Exception):
    def __init__(self, status, reason, close=""):
        super().__init__(reason)
        self.status = status
        self.reason = reason
        self.close = close


def read_table(path, fields):
    reader = None
    if fields == ORDER_FIELDS:
        identity = KEY
    elif fields == MARK_FIELDS:
        identity = ("signal", "security_id")
    elif fields == CLOSE_FIELDS:
        identity = ("date", "security_id")
    else:
        identity = ("date",)
    try:
        with path.open(encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle, strict=True)
            if reader.fieldnames != list(fields):
                raise Problem("STOP", f"{path.name}: invalid header")
            rows = []
            for row in reader:
                malformed = None in row or any(value is None for value in row.values())
                if malformed:
                    if any(not row.get(field) for field in identity):
                        raise Problem("STOP", f"{path.name}: malformed row without key near line {reader.line_num}")
                    row = {field: row.get(field) or "" for field in fields}
                    row["_problem"] = f"{path.name}: malformed row near line {reader.line_num}"
                rows.append(row)
            return rows
    except FileNotFoundError as exc:
        raise Problem("UNKNOWN", f"missing file {path.name}") from exc
    except UnicodeError as exc:
        raise Problem("STOP", f"{path.name}: invalid UTF-8") from exc
    except csv.Error as exc:
        line = reader.reader.line_num if reader is not None else "unknown"
        raise Problem("STOP", f"{path.name}: invalid CSV near line {line}") from exc
    except OSError as exc:
        raise Problem("UNKNOWN", f"cannot read {path.name}: {exc}") from exc


def number(value, field):
    if value is None or not value.strip():
        raise Problem("UNKNOWN", f"missing {field}")
    try:
        return Fraction(value.strip())
    except (ValueError, ZeroDivisionError, OverflowError) as exc:
        raise Problem("STOP", f"invalid {field}") from exc


def whole(value, field):
    parsed = number(value, field)
    if parsed.denominator != 1:
        raise Problem("STOP", f"noninteger {field}")
    return parsed.numerator


def iso(value, field):
    if not value:
        raise Problem("UNKNOWN", f"missing {field}")
    try:
        parsed = date.fromisoformat(value)
    except (ValueError, TypeError) as exc:
        raise Problem("STOP", f"invalid {field}") from exc
    if parsed.isoformat() != value:
        raise Problem("STOP", f"invalid {field}")
    return parsed


def calendar_dates(input_dir):
    rows = read_table(input_dir / "calendar.csv", ("date",))
    if not rows:
        raise Problem("UNKNOWN", "empty calendar")
    for row in rows:
        if row.get("_problem"):
            raise Problem("STOP", row["_problem"])
    dates = [iso(row["date"], "calendar date") for row in rows]
    if any(left >= right for left, right in zip(dates, dates[1:])):
        raise Problem("STOP", "calendar dates duplicate or out of order")
    return dates


def signal_time(value, signal):
    if not value:
        raise Problem("UNKNOWN", "missing signal_at_utc")
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if stamp.tzinfo is None or stamp.utcoffset() is None:
            raise ValueError("timezone absent")
        stamp = stamp.astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError) as exc:
        raise Problem("STOP", "invalid signal_at_utc") from exc
    if stamp.date() != signal or stamp.time() != time(23):
        raise Problem("STOP", "signal_at_utc is not 23:00 UTC on signal")


def cent_limit(mark, quantity):
    cents = mark * (105 if quantity > 0 else 95)
    rounded = cents.numerator // cents.denominator
    if quantity < 0 and cents.denominator != 1:
        rounded += 1
    return Fraction(rounded, 100)


def unique(rows, key_func, key, label):
    matches = [row for row in rows if key_func(row) == key]
    if not matches:
        raise Problem("UNKNOWN", f"missing {label}")
    if len(matches) != 1:
        raise Problem("STOP", f"duplicate {label}")
    if matches[0].get("_problem"):
        raise Problem("STOP", matches[0]["_problem"])
    return matches[0]


def market_table(input_dir, signal, kind, cache):
    ident = (signal, kind)
    if ident not in cache:
        fields = MARK_FIELDS if kind == "marks" else CLOSE_FIELDS
        try:
            cache[ident] = read_table(input_dir / "market" / signal / (kind + ".csv"), fields)
        except Problem as issue:
            cache[ident] = issue
    if isinstance(cache[ident], Problem):
        raise cache[ident]
    return cache[ident]


def evaluate(order, input_dir, dates, cache):
    key = tuple(order[field] for field in KEY)
    if any(not value or value != value.strip() for value in key):
        raise Problem("STOP", "empty or padded key")
    _, signal_text, execution_text, security = key
    signal = iso(signal_text, "signal")
    execution = iso(execution_text, "execution")
    if execution <= signal:
        raise Problem("STOP", "execution is not after signal")
    if signal not in dates:
        raise Problem("UNKNOWN", "signal absent from calendar")
    index = dates.index(signal)
    if index + 1 == len(dates):
        raise Problem("UNKNOWN", "next session absent from calendar")
    if execution != dates[index + 1]:
        raise Problem("STOP", "execution is not the next calendar session")
    held = whole(order["held_at_signal"], "held_at_signal")
    quantity = whole(order["signed_order"], "signed_order")
    order_mark = number(order["signal_mark_usd"], "signal_mark_usd")
    declared_limit = number(order["order_limit_usd"], "order_limit_usd")
    if held < 0 or quantity == 0 or order_mark <= 0 or declared_limit < 0:
        raise Problem("STOP", "invalid holdings, order, mark or limit")
    if quantity < 0 and -quantity > held:
        raise Problem("STOP", "sale exceeds available shares")
    marks = market_table(input_dir, signal_text, "marks", cache)
    mark = unique(marks, lambda row: (row["signal"], row["security_id"]),
                  (signal_text, security), "signal mark")
    if mark["signal"] != signal_text:
        raise Problem("STOP", "mark has wrong signal")
    signal_time(mark["signal_at_utc"], signal)
    if iso(mark["next_session"], "mark next_session") != execution:
        raise Problem("STOP", "mark next_session disagrees with execution")
    if mark["active"] not in ("0", "1"):
        raise Problem("STOP", "invalid active flag")
    if mark["active"] == "0" and quantity > 0:
        raise Problem("STOP", "inactive issue cannot be bought")
    market_mark = number(mark["mark_usd"], "mark_usd")
    if market_mark <= 0 or order_mark != market_mark:
        raise Problem("STOP", "order mark differs from market mark")
    limit = cent_limit(market_mark, quantity)
    if declared_limit != limit:
        raise Problem("STOP", "order limit disagrees with cent rule")
    closes = market_table(input_dir, signal_text, "closes", cache)
    close = unique(closes, lambda row: (row["date"], row["security_id"]),
                   (execution_text, security), "execution close")
    if close["status"] != CONDITIONAL_STATUS:
        raise Problem("UNKNOWN", "unsupported close status", close["close_usd"])
    price = number(close["close_usd"], "close_usd")
    if price <= 0:
        raise Problem("STOP", "nonpositive close", close["close_usd"])
    price_text = str(price)
    if (quantity > 0 and price > limit) or (quantity < 0 and price < limit):
        return key + ("0", ""), key + ("LIMIT_REFUSAL", "close outside limit", price_text)
    return key + (str(quantity), price_text), key + ("CONDITIONAL_FULL", "close within limit", price_text)


def market_issues(cache, groups, dates):
    """Report identifiable unused defects without suppressing independent fills."""
    result = []
    used_marks = {(key[1], key[3]) for key in groups}
    used_closes = {(key[1], key[2], key[3]) for key in groups}
    for (signal, kind), rows in cache.items():
        if isinstance(rows, Problem):
            continue
        buckets = defaultdict(list)
        if kind == "marks":
            for row in rows:
                if row["signal"] == signal:
                    buckets[(signal, row["security_id"])].append(row)
            for key, entries in buckets.items():
                if key not in used_marks and (len(entries) > 1 or any(r.get("_problem") for r in entries)):
                    reason = "duplicate unused signal mark" if len(entries) > 1 else entries[0]["_problem"]
                    result.append(("", signal, "", key[1], "STOP", reason, ""))
        else:
            try:
                signal_date = date.fromisoformat(signal)
                idx = dates.index(signal_date)
                next_session = dates[idx + 1].isoformat()
            except (ValueError, IndexError):
                continue
            for row in rows:
                if row["date"] == next_session:
                    buckets[(signal, row["date"], row["security_id"])].append(row)
            for key, entries in buckets.items():
                if key not in used_closes and (len(entries) > 1 or any(r.get("_problem") for r in entries)):
                    reason = "duplicate unused execution close" if len(entries) > 1 else entries[0]["_problem"]
                    result.append(("", signal, key[1], key[2], "STOP", reason, ""))
    return result

def compute(input_dir):
    try:
        orders = read_table(input_dir / "archive_orders.csv", ORDER_FIELDS)
    except Problem as issue:
        return [], [("", "", "", "", issue.status, issue.reason, "")]
    if not orders:
        return [], [("", "", "", "", "UNKNOWN", "empty order set", "")]
    try:
        dates = calendar_dates(input_dir)
        calendar_problem = None
    except Problem as issue:
        dates, calendar_problem = [], issue
    groups = defaultdict(list)
    for row in orders:
        groups[tuple(row[field] for field in KEY)].append(row)
    fills, diagnostics, cache = [], [], {}
    for key in sorted(groups, key=lambda x: (x[2], x[1], x[0], x[3])):
        try:
            if len(groups[key]) != 1:
                raise Problem("STOP", "duplicate order key")
            if groups[key][0].get("_problem"):
                raise Problem("STOP", groups[key][0]["_problem"])
            if calendar_problem is not None:
                raise calendar_problem
            fill, diagnostic = evaluate(groups[key][0], input_dir, dates, cache)
            fills.append(fill)
            diagnostics.append(diagnostic)
        except Problem as issue:
            diagnostics.append(key + (issue.status, issue.reason, issue.close))
    diagnostics.extend(market_issues(cache, groups, dates))
    diagnostics.sort(key=lambda x: (x[2], x[1], x[0], x[3]))
    return fills, diagnostics


def write_csv(path, fields, rows):
    with path.open("x", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(fields)
        writer.writerows(rows)


def run(input_dir, output_dir):
    fills, diagnostics = compute(input_dir)
    counts = {name: sum(row[4] == name for row in diagnostics) for name in
              ("CONDITIONAL_FULL", "LIMIT_REFUSAL", "UNKNOWN", "STOP")}
    status = "STOP" if counts["STOP"] else "UNKNOWN" if counts["UNKNOWN"] else "PASS"
    output_dir.mkdir(parents=True, exist_ok=False)
    write_csv(output_dir / "fills.csv", FILL_FIELDS, fills)
    write_csv(output_dir / "diagnostics.csv", DIAGNOSTIC_FIELDS, diagnostics)
    (output_dir / "summary.json").write_text(json.dumps({"status": status, "counts": counts,
        "diagnostic_keys": len(diagnostics), "determined_fills": len(fills)}, sort_keys=True) + "\n", encoding="utf-8")
    for row in diagnostics:
        if row[4] in ("STOP", "UNKNOWN"):
            print(f"{row[4]} {tuple(row[:4])} {row[5]}", file=sys.stderr)
    print(f"{status} keys={len(diagnostics)} fills={len(fills)} " +
          " ".join(f"{name}={counts[name]}" for name in counts))
    return 1 if status == "STOP" else 2 if status == "UNKNOWN" else 0


def main(argv):
    if len(argv) != 3:
        print("STOP usage: run.py INPUT_DIR NEW_OUTPUT_DIR", file=sys.stderr)
        return 2
    try:
        return run(Path(argv[1]), Path(argv[2]))
    except (OSError, UnicodeError, csv.Error, ValueError) as exc:
        print(f"STOP output: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
