#!/usr/bin/env python3
"""Check the pinned R20 Terra A archive and its result without importing the module."""

import csv
import sys
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from fractions import Fraction
from pathlib import Path


KEY = ("model", "signal", "execution", "security_id")
ORDERS = KEY + ("held_at_signal", "signed_order", "signal_mark_usd", "order_limit_usd")
FILLS = KEY + ("archived_fill", "fill_price_usd")
COST = KEY + ("commission_usd",)
COUNTS = {"H": 24, "B": 20, "M": 23}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def table(path, columns):
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        require(tuple(next(reader, ())) == columns, f"{path.name} header")
        rows = {}
        for row in reader:
            key = tuple(row[:len(KEY)])
            require(len(row) == len(columns), f"{path.name} row shape {key}")
            require(key not in rows, f"{path.name} duplicate {key}")
            rows[key] = row[len(KEY):]
        return rows


def check(input_dir, result_file):
    orders = table(input_dir / "archive_orders.csv", ORDERS)
    fills = table(input_dir / "archive_fills.csv", FILLS)
    actual = table(result_file, COST)
    mismatched_keys = (orders.keys() ^ fills.keys()) | (orders.keys() ^ actual.keys())
    require(not mismatched_keys, f"key mismatch {sorted(mismatched_keys)[:1]}")
    counts = Counter(key[0] for key in orders)
    require(counts == COUNTS, f"archive counts {counts}")
    sessions = {"2019-12-31": "2020-01-02", "2020-01-31": "2020-02-03"}
    totals = defaultdict(Fraction)
    for key, order in orders.items():
        book, signal, session, _ = key
        require(sessions.get(signal) == session, f"archive dates {key}")
        held, qty = map(int, order[:2])
        mark, declared_limit = map(Decimal, order[2:])
        amount = int(fills[key][0])
        price = Decimal(fills[key][1])
        factor, rounding = ("1.05", ROUND_FLOOR) if qty > 0 else ("0.95", ROUND_CEILING)
        limit = (mark * Decimal(factor)).quantize(Decimal("0.01"), rounding=rounding)
        require(held >= 0 and mark > 0 and limit == declared_limit, f"holdings or limit {key}")
        require(0 < abs(amount) == abs(qty) and qty * amount > 0, f"archive fill {key}")
        require(price > 0 and (price <= limit if qty > 0 else price >= limit and -amount <= held),
                f"execution price or shares {key}")
        commission = Fraction(abs(amount), 1) * Fraction(price) * Fraction("0.0003")
        require(Fraction(actual[key][0]) == commission, f"commission {key}")
        totals[book] += commission
    dates = [date.fromisoformat(key[2]) for key in actual]
    require(dates == sorted(dates), "execution order")
    print(f"PASS independent exact comparison {len(actual)}/{len(orders)}")
    for book in COUNTS:
        print(f"{book} fills={counts[book]} commission_usd={totals[book]}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("STOP usage: independent_check.py INPUT_DIR RESULT_FILE")
    try:
        check(Path(sys.argv[1]), Path(sys.argv[2]))
    except (ValueError, ArithmeticError, csv.Error, OSError) as exc:
        sys.exit(f"STOP {exc}")
