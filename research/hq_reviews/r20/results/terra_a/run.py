#!/usr/bin/env python3
"""Validate already archived fills and compute exact commissions."""

import csv
import sys
from datetime import date
from fractions import Fraction
from pathlib import Path


KEY = ("model", "signal", "execution", "security_id")
ORDER_FIELDS = KEY + ("held_at_signal", "signed_order", "signal_mark_usd", "order_limit_usd")
FILL_FIELDS = KEY + ("archived_fill", "fill_price_usd")
COST_FIELDS = KEY + ("commission_usd",)
RATE = Fraction(3, 10_000)


class Stop(Exception):
    """Invalid or insufficient input prevents an accepted result."""


def number(value, field, key):
    if value is None or not value.strip():
        raise Stop(f"{key} missing {field}")
    try:
        return Fraction(value.strip())
    except (ValueError, ZeroDivisionError, OverflowError) as exc:
        raise Stop(f"{key} invalid {field}: {value!r}") from exc


def integer(value, field, key):
    result = number(value, field, key)
    if result.denominator != 1:
        raise Stop(f"{key} noninteger {field}: {value!r}")
    return result.numerator


def iso(value, field, key):
    try:
        parsed = date.fromisoformat(value)
    except (ValueError, TypeError) as exc:
        raise Stop(f"{key} invalid {field}: {value!r}") from exc
    if parsed.isoformat() != value:
        raise Stop(f"{key} invalid {field}: {value!r}")
    return parsed


def read_rows(path, fields):
    rows = {}
    reader = None
    try:
        with path.open(encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle, strict=True)
            if reader.fieldnames != list(fields):
                raise Stop(f"{path.name} invalid header: {reader.fieldnames!r}")
            for row in reader:
                key = tuple(row.get(field) for field in KEY)
                if None in row or any(value is None for value in row.values()):
                    raise Stop(f"{key} malformed row in {path.name}")
                if any(not value or value != value.strip() for value in key):
                    raise Stop(f"{key} empty or padded key in {path.name}")
                if key in rows:
                    raise Stop(f"{key} duplicate key in {path.name}")
                signal = iso(row["signal"], "signal", key)
                execution = iso(row["execution"], "execution", key)
                if signal >= execution:
                    raise Stop(f"{key} execution is not after signal")
                rows[key] = row
    except UnicodeError as exc:
        raise Stop(f"{path.name} invalid UTF-8: {exc}") from exc
    except csv.Error as exc:
        line = reader.reader.line_num if reader is not None else "unknown"
        raise Stop(f"{path.name} malformed CSV near line {line}: {exc}") from exc
    return rows


def cent_limit(mark, side):
    cents = mark * (105 if side > 0 else 95)
    rounded = cents.numerator // cents.denominator
    if side < 0 and cents.denominator != 1:
        rounded += 1
    return Fraction(rounded, 100)


def calculate(orders, fills):
    if not orders and not fills:
        raise Stop("no orders or fills: insufficient evidence")
    missing = orders.keys() - fills.keys()
    extra = fills.keys() - orders.keys()
    if missing:
        raise Stop(f"{min(missing)} missing fill")
    if extra:
        raise Stop(f"{min(extra)} missing order")
    result = []
    for key in sorted(orders, key=lambda x: (x[2], x[1], x[0], x[3])):
        order, fill = orders[key], fills[key]
        held = integer(order["held_at_signal"], "held_at_signal", key)
        quantity = integer(order["signed_order"], "signed_order", key)
        executed = integer(fill["archived_fill"], "archived_fill", key)
        mark = number(order["signal_mark_usd"], "signal_mark_usd", key)
        limit = number(order["order_limit_usd"], "order_limit_usd", key)
        if held < 0 or quantity == 0 or mark <= 0 or limit < 0:
            raise Stop(f"{key} invalid holdings, order, mark or limit")
        if limit != cent_limit(mark, quantity):
            raise Stop(f"{key} wrong order limit: {limit} != {cent_limit(mark, quantity)}")
        if executed * quantity < 0 or abs(executed) > abs(quantity):
            raise Stop(f"{key} fill direction or quantity conflicts with order")
        if executed < 0 and -executed > held:
            raise Stop(f"{key} sale exceeds available shares")
        raw_price = fill["fill_price_usd"]
        if executed == 0:
            if raw_price.strip() and number(raw_price, "fill_price_usd", key) < 0:
                raise Stop(f"{key} negative price for zero fill")
            commission = Fraction(0)
        else:
            price = number(raw_price, "fill_price_usd", key)
            if price <= 0 or (quantity > 0 and price > limit) or (quantity < 0 and price < limit):
                raise Stop(f"{key} fill price outside order limit")
            commission = RATE * abs(executed) * price
        result.append(key + (str(commission),))
    return result


def run(input_dir, output_dir):
    orders = read_rows(input_dir / "archive_orders.csv", ORDER_FIELDS)
    fills = read_rows(input_dir / "archive_fills.csv", FILL_FIELDS)
    result = calculate(orders, fills)
    output_dir.mkdir(parents=True, exist_ok=False)
    temporary = output_dir / ".expected_cost.csv.tmp"
    try:
        with temporary.open("x", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle, lineterminator="\n")
            writer.writerow(COST_FIELDS)
            writer.writerows(result)
        temporary.replace(output_dir / "expected_cost.csv")
    except OSError:
        temporary.unlink(missing_ok=True)
        output_dir.rmdir()
        raise
    print(f"PASS expected_cost.csv rows={len(result)}")


def main(argv):
    if len(argv) != 3:
        print("STOP usage: run.py INPUT_DIR OUTPUT_DIR", file=sys.stderr)
        return 2
    try:
        run(Path(argv[1]), Path(argv[2]))
    except (Stop, OSError, csv.Error) as exc:
        print(f"STOP {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
