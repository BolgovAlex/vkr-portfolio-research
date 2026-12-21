#!/usr/bin/env python3
"""Compute conditional fills and exact fees for independently sealed packets."""

import csv
import json
import sys
from collections import defaultdict
from datetime import date
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import packets
import r21_core as core


BOOKS = ("H", "B", "M")
SIGNALS = ("2019-12-31", "2020-01-31")
ENDS = ("2020-01-31", "2020-02-03")
KEY = packets.TRADE
ORDER_FIELDS = packets.FIELDS
PACKAGE = packets.PACKAGE
PACKET_FIELDS = PACKAGE + ("order_count", "orders_sha256")
HOLD_FIELDS = ("model", "signal", "security_id", "held_shares", "mark_usd")
FILL_FIELDS = KEY + ("archived_fill", "fill_price_usd")
COST_FIELDS = KEY + ("commission_usd",)
DETAIL_FIELDS = KEY + ("status", "reason", "close_usd")
PACKET_DIAGNOSTIC_FIELDS = PACKAGE + ("status", "reason", "order_count")
RATE = Fraction(3, 10_000)


def expected_packets(dates):
    if dates[0].isoformat() != SIGNALS[0] or dates[-1].isoformat() not in ENDS:
        raise core.Problem("UNKNOWN", "calendar boundaries do not identify an R22 window")
    expected = []
    for signal in SIGNALS:
        day = date.fromisoformat(signal)
        if day > dates[-1]:
            continue
        if day not in dates:
            raise core.Problem("UNKNOWN", f"signal absent from calendar: {signal}")
        index = dates.index(day)
        if index + 1 == len(dates):
            continue
        execution = dates[index + 1].isoformat()
        expected.extend((book, signal, execution) for book in BOOKS)
    if not expected:
        raise core.Problem("UNKNOWN", "calendar establishes no packet")
    return expected


def packet_table(path):
    reader = None
    try:
        with path.open(encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle, strict=True)
            if reader.fieldnames != list(PACKET_FIELDS):
                raise core.Problem("STOP", "packets.csv: invalid header")
            rows = []
            for row in reader:
                malformed = None in row or any(value is None for value in row.values())
                if malformed:
                    if any(not row.get(field) for field in PACKAGE):
                        raise core.Problem("STOP", f"packets.csv: malformed row without key near line {reader.line_num}")
                    row = {field: row.get(field) or "" for field in PACKET_FIELDS}
                    row["_problem"] = f"packets.csv: malformed row near line {reader.line_num}"
                rows.append(row)
            return rows
    except FileNotFoundError as exc:
        raise core.Problem("UNKNOWN", "missing packets.csv") from exc
    except UnicodeError as exc:
        raise core.Problem("STOP", "packets.csv: invalid UTF-8") from exc
    except csv.Error as exc:
        line = reader.reader.line_num if reader is not None else "unknown"
        raise core.Problem("STOP", f"packets.csv: invalid CSV near line {line}") from exc
    except OSError as exc:
        raise core.Problem("UNKNOWN", f"cannot read packets.csv: {exc}") from exc

def holdings_table(path):
    reader = None
    try:
        with path.open(encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle, strict=True)
            if reader.fieldnames != list(HOLD_FIELDS):
                raise core.Problem("STOP", "holdings.csv: invalid header")
            rows = []
            for row in reader:
                malformed = None in row or any(value is None for value in row.values())
                if malformed:
                    if any(not row.get(field) for field in HOLD_FIELDS[:3]):
                        raise core.Problem("STOP", f"holdings.csv: malformed row without key near line {reader.line_num}")
                    row = {field: row.get(field) or "" for field in HOLD_FIELDS}
                    row["_problem"] = f"holdings.csv: malformed row near line {reader.line_num}"
                rows.append(row)
            return rows
    except FileNotFoundError as exc:
        raise core.Problem("UNKNOWN", "missing holdings.csv") from exc
    except UnicodeError as exc:
        raise core.Problem("STOP", "holdings.csv: invalid UTF-8") from exc
    except csv.Error as exc:
        line = reader.reader.line_num if reader is not None else "unknown"
        raise core.Problem("STOP", f"holdings.csv: invalid CSV near line {line}") from exc
    except OSError as exc:
        raise core.Problem("UNKNOWN", f"cannot read holdings.csv: {exc}") from exc


def check_holding(order, holdings):
    identity = (order["model"], order["signal"], order["security_id"])
    position = core.unique(holdings, lambda row: (row["model"], row["signal"], row["security_id"]),
                           identity, "holding")
    held = core.whole(position["held_shares"], "held_shares")
    declared = core.whole(order["held_at_signal"], "held_at_signal")
    if held < 0 or held != declared:
        raise core.Problem("STOP", "held_at_signal disagrees with holding")
    mark = core.number(position["mark_usd"], "holding mark_usd")
    order_mark = core.number(order["signal_mark_usd"], "signal_mark_usd")
    if mark <= 0 or mark != order_mark:
        raise core.Problem("STOP", "holding mark disagrees with order mark")


def compute(input_dir):
    try:
        dates = core.calendar_dates(input_dir)
        expected = expected_packets(dates)
        packet_rows = packet_table(input_dir / "packets.csv")
        orders = core.read_table(input_dir / "orders.csv", ORDER_FIELDS)
    except core.Problem as issue:
        return [], [], [("", "", "", issue.status, issue.reason, "")], [], 0
    expected_set = set(expected)
    packet_groups, order_groups = defaultdict(list), defaultdict(list)
    for row in packet_rows:
        packet_groups[tuple(row[field] for field in PACKAGE)].append(row)
    for row in orders:
        order_groups[tuple(row[field] for field in PACKAGE)].append(row)
    packet_diagnostics, details, ready = [], [], {}
    for key in sorted(set(packet_groups) - expected_set):
        packet_diagnostics.append(key + ("STOP", "unexpected packet", str(len(order_groups[key]))))
    for key in sorted(set(order_groups) - expected_set):
        packet_diagnostics.append(key + ("STOP", "order outside expected schedule", str(len(order_groups[key]))))
    # All packet commitments are checked before any holding, mark or close is read
    for key in expected:
        group, submissions = packet_groups.get(key, []), order_groups.get(key, [])
        if not group:
            packet_diagnostics.append(key + ("UNKNOWN", "missing expected packet", str(len(submissions))))
            continue
        if len(group) != 1:
            packet_diagnostics.append(key + ("STOP", "duplicate packet", str(len(submissions))))
            continue
        if group[0].get("_problem"):
            packet_diagnostics.append(key + ("STOP", group[0]["_problem"], str(len(submissions))))
            continue
        try:
            packets.verify(group, submissions)
        except (ValueError, KeyError, TypeError) as exc:
            packet_diagnostics.append(key + ("STOP", f"packet verification: {exc}", str(len(submissions))))
            continue
        ready[key] = (group, submissions)
    if any(submissions for _, submissions in ready.values()):
        try:
            holdings, holding_problem = holdings_table(input_dir / "holdings.csv"), None
        except core.Problem as issue:
            holdings, holding_problem = [], issue
    else:
        holdings, holding_problem = [], None
    fills, costs, cache = [], [], {}
    for key in expected:
        if key not in ready:
            continue
        group, submissions = ready[key]
        packet_fills, packet_costs, packet_details, problems = [], [], [], []
        for order in submissions:
            trade_key = tuple(order[field] for field in KEY)
            try:
                if holding_problem is not None:
                    raise holding_problem
                check_holding(order, holdings)
                fill, detail = core.evaluate(order, input_dir, dates, cache)
                qty = int(fill[-2])
                commission = RATE * abs(qty) * Fraction(fill[-1]) if qty else Fraction(0)
                packet_fills.append(dict(zip(FILL_FIELDS, fill)))
                packet_costs.append(dict(zip(COST_FIELDS, trade_key + (str(commission),))))
                packet_details.append(detail)
            except core.Problem as issue:
                problems.append((issue.status, trade_key, issue.reason))
                packet_details.append(trade_key + (issue.status, issue.reason, issue.close))
        details.extend(packet_details)
        if problems:
            status = "STOP" if any(item[0] == "STOP" for item in problems) else "UNKNOWN"
            first = next(item for item in problems if item[0] == status)
            packet_diagnostics.append(key + (status, f"{first[1]} {first[2]}", str(len(submissions))))
            continue
        try:
            packets.verify(group, submissions, fills=packet_fills, expected_cost=packet_costs)
        except (ValueError, KeyError, TypeError) as exc:
            packet_diagnostics.append(key + ("STOP", f"output verification: {exc}", str(len(submissions))))
            continue
        fills.extend(packet_fills)
        costs.extend(packet_costs)
        packet_diagnostics.append(key + ("PASS", "complete", str(len(submissions))))
    order_key_groups = defaultdict(list)
    for row in orders:
        order_key_groups[tuple(row[field] for field in KEY)].append(row)
    for issue in core.market_issues(cache, order_key_groups, dates):
        details.append(issue)
        packet_diagnostics.append((issue[0], issue[1], issue[2], "STOP", f"{issue[:4]} {issue[5]}", ""))
    return fills, costs, packet_diagnostics, details, len(expected)


def write_csv(path, fields, rows):
    with path.open("x", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run(input_dir, output_dir):
    fills, costs, packet_diag, details, expected_count = compute(input_dir)
    bad = [row for row in packet_diag if row[3] in ("STOP", "UNKNOWN")]
    status = "STOP" if any(row[3] == "STOP" for row in bad) else "UNKNOWN" if bad else "PASS"
    if status == "PASS":
        try:
            packet_rows = packet_table(input_dir / "packets.csv")
            order_rows = core.read_table(input_dir / "orders.csv", ORDER_FIELDS)
            packets.verify(packet_rows, order_rows, fills=fills, expected_cost=costs)
        except (core.Problem, ValueError, KeyError, TypeError) as exc:
            status = "STOP"
            packet_diag.append(("", "", "", "STOP", f"full verification: {exc}", ""))
    output_dir.mkdir(parents=True, exist_ok=False)
    target = output_dir if status == "PASS" else output_dir / "partial"
    if status != "PASS":
        target.mkdir()
    sort_key = lambda row: (row["execution"], row["signal"], row["model"], row["security_id"])
    write_csv(target / "fills.csv", FILL_FIELDS, sorted(fills, key=sort_key))
    write_csv(target / "expected_cost.csv", COST_FIELDS, sorted(costs, key=sort_key))
    write_csv(output_dir / "packet_diagnostics.csv", PACKET_DIAGNOSTIC_FIELDS,
              [dict(zip(PACKET_DIAGNOSTIC_FIELDS, row)) for row in packet_diag])
    write_csv(output_dir / "diagnostics.csv", DETAIL_FIELDS,
              [dict(zip(DETAIL_FIELDS, row)) for row in details])
    summary = {"status": status, "expected_packets": expected_count,
               "complete_packets": sum(row[3] == "PASS" for row in packet_diag),
               "complete_orders": len(fills), "packet_trust": "external_verification_required"}
    (output_dir / "summary.json").write_text(json.dumps(summary, sort_keys=True) + "\n", encoding="utf-8")
    for row in packet_diag:
        if row[3] in ("STOP", "UNKNOWN"):
            print(f"{row[3]} {tuple(row[:3])} {row[4]}", file=sys.stderr)
    print(f"{status} packets={summary['complete_packets']}/{expected_count} orders={len(fills)}")
    return 1 if status == "STOP" else 2 if status == "UNKNOWN" else 0


def main(argv):
    if len(argv) != 3:
        print("STOP usage: run.py INPUT_DIR NEW_OUTPUT_DIR", file=sys.stderr)
        return 2
    try:
        return run(Path(argv[1]), Path(argv[2]))
    except (OSError, UnicodeError, csv.Error, ValueError, KeyError, ZeroDivisionError, OverflowError) as exc:
        print(f"STOP output: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
