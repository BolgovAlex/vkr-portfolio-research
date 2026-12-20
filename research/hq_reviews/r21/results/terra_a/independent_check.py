#!/usr/bin/env python3
"""Check the pinned R21 Terra A example using only prepared inputs and outputs."""

import csv
import json
import sys
from collections import Counter
from datetime import datetime, time, timezone
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from fractions import Fraction
from pathlib import Path


KEY = ("model", "signal", "execution", "security_id")
ORDERS = KEY + ("held_at_signal", "signed_order", "signal_mark_usd", "order_limit_usd")
MARKS = ("signal", "security_id", "active", "signal_at_utc", "next_session", "mark_usd")
CLOSES = ("date", "security_id", "close_usd", "status")
FILLS = KEY + ("archived_fill", "fill_price_usd")
DIAGNOSTICS = KEY + ("status", "reason", "close_usd")
SESSIONS = {"2019-12-31": "2020-01-02", "2020-01-31": "2020-02-03"}
EXPECTED_BOOKS = {"B": 20, "H": 24, "M": 23}
EXPECTED_SIGNALS = {"2019-12-31": 30, "2020-01-31": 37}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def table(path, fields, keys):
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.reader(handle, strict=True)
        require(tuple(next(reader, ())) == fields, f"{path.name} header")
        rows = {}
        for values in reader:
            require(len(values) == len(fields), f"{path.name} row shape at {reader.line_num}")
            row = dict(zip(fields, values))
            key = tuple(row[name] for name in keys)
            require(all(key) and key not in rows, f"{path.name} key {key}")
            rows[key] = row
        return rows


def check(source, output):
    calendar = list(table(source / "calendar.csv", ("date",), ("date",)))
    days = [datetime.strptime(key[0], "%Y-%m-%d").date() for key in calendar]
    require(days == sorted(days) and len(days) == 23, "archive calendar")
    next_session = dict(zip(calendar, calendar[1:]))
    for signal, execution in SESSIONS.items():
        require(next_session.get((signal,)) == (execution,),
                f"calendar session {signal}")
    orders = table(source / "archive_orders.csv", ORDERS, KEY)
    actual = table(output / "fills.csv", FILLS, KEY)
    report = table(output / "diagnostics.csv", DIAGNOSTICS, KEY)
    require(orders.keys() == actual.keys() == report.keys(), "archive input/output key sets")
    require(Counter(key[0] for key in orders) == EXPECTED_BOOKS, "archive books")
    require(Counter(key[1] for key in orders) == EXPECTED_SIGNALS, "archive signals")
    require(list(actual) == list(report) == sorted(actual, key=lambda x: (x[2], x[1], x[0], x[3])),
            "output chronological order")
    marks, closes = {}, {}
    for signal in SESSIONS:
        market = source / "market" / signal
        marks[signal] = table(market / "marks.csv", MARKS, ("signal", "security_id"))
        closes[signal] = table(market / "closes.csv", CLOSES, ("date", "security_id"))

    counts = dict.fromkeys(("CONDITIONAL_FULL", "LIMIT_REFUSAL", "STOP", "UNKNOWN"), 0)
    exits = 0
    for key, order in orders.items():
        _, signal, execution, issue = key
        require(execution == SESSIONS[signal], f"order session {key}")
        mark = marks[signal][signal, issue]
        close = closes[signal][execution, issue]
        timestamp = datetime.fromisoformat(mark["signal_at_utc"])
        require(timestamp.utcoffset() is not None, f"signal timestamp timezone {key}")
        timestamp = timestamp.astimezone(timezone.utc)
        require(timestamp.date().isoformat() == signal and timestamp.time() == time(23),
                f"signal timestamp {key}")
        require(mark["next_session"] == execution and mark["active"] in ("0", "1"),
                f"mark metadata {key}")
        held, qty = int(order["held_at_signal"]), int(order["signed_order"])
        require(qty != 0 and held >= 0 and held + qty >= 0, f"quantity {key}")
        require(mark["active"] == "1" or qty < 0, f"admission {key}")
        exits += mark["active"] == "0" and qty < 0
        signal_price = Decimal(mark["mark_usd"])
        require(signal_price > 0 and signal_price == Decimal(order["signal_mark_usd"]),
                f"signal mark {key}")
        scale, round_mode = ("1.05", ROUND_FLOOR) if qty > 0 else ("0.95", ROUND_CEILING)
        limit = (signal_price * Decimal(scale)).quantize(Decimal("0.01"), rounding=round_mode)
        require(limit == Decimal(order["order_limit_usd"]), f"limit {key}")
        price = Decimal(close["close_usd"])
        require(price > 0 and close["status"] == "conditional_nominal_vendor_close",
                f"conditional close {key}")
        allowed = price <= limit if qty > 0 else price >= limit
        expected = "CONDITIONAL_FULL" if allowed else "LIMIT_REFUSAL"
        counts[expected] += 1
        require(int(actual[key]["archived_fill"]) == (qty if allowed else 0), f"fill {key}")
        fill_price = actual[key]["fill_price_usd"]
        if allowed:
            require(fill_price and Fraction(fill_price) == Fraction(price), f"fill price {key}")
        else:
            require(not fill_price, f"refused order price {key}")
        require(report[key]["status"] == expected and report[key]["reason"]
                and Fraction(report[key]["close_usd"]) == Fraction(price), f"diagnostics {key}")

    summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
    require(summary == {"status": "PASS", "counts": counts, "diagnostic_keys": len(orders),
                        "determined_fills": len(orders)}, "output summary")
    print(f"PASS independent exact comparison {len(actual)}/{len(orders)}")
    print(" ".join(f"{key}={value}" for key, value in counts.items()))
    print(" ".join(f"{key}={value}" for key, value in EXPECTED_SIGNALS.items()))
    print(f"inactive_exit_orders={exits}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("STOP usage: independent_check.py PREPARED_INPUT OUTPUT_DIR")
    try:
        check(Path(sys.argv[1]), Path(sys.argv[2]))
    except (ValueError, KeyError, ArithmeticError, csv.Error, OSError) as exc:
        sys.exit(f"STOP {exc}")
