#!/usr/bin/env python3
"""Check complete packet outputs and exact fees without an archive oracle."""

import csv
import sys
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import packets


KEY = packets.TRADE
ORDER_FIELDS = packets.FIELDS
PACKET_FIELDS = packets.PACKAGE + ("order_count", "orders_sha256")
FILL_FIELDS = KEY + ("archived_fill", "fill_price_usd")
COST_FIELDS = KEY + ("commission_usd",)
RATE = Fraction(3, 10_000)


def read(path, fields):
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle, strict=True)
        if reader.fieldnames != list(fields):
            raise ValueError(f"{path.name}: invalid header")
        result = []
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f"{path.name}: malformed row near line {reader.line_num}")
            result.append(row)
        return result


def check(input_dir, output_dir):
    packet_rows = read(input_dir / "packets.csv", PACKET_FIELDS)
    order_rows = read(input_dir / "orders.csv", ORDER_FIELDS)
    fills = read(output_dir / "fills.csv", FILL_FIELDS)
    costs = read(output_dir / "expected_cost.csv", COST_FIELDS)
    packets.verify(packet_rows, order_rows, fills=fills, expected_cost=costs)
    order_by_key = packets.unique(order_rows)
    fill_by_key = packets.unique(fills)
    cost_by_key = packets.unique(costs)
    for key, order in order_by_key.items():
        fill, cost = fill_by_key[key], cost_by_key[key]
        order_qty, fill_qty = int(order["signed_order"]), int(fill["archived_fill"])
        if fill_qty not in (0, order_qty):
            raise ValueError(("fill direction or amount", key))
        commission = Fraction(cost["commission_usd"])
        if fill_qty == 0:
            if fill["fill_price_usd"] or commission != 0:
                raise ValueError(("refusal price or commission", key))
            continue
        price, limit = Fraction(fill["fill_price_usd"]), Fraction(order["order_limit_usd"])
        if price <= 0 or (order_qty > 0 and price > limit) or (order_qty < 0 and price < limit):
            raise ValueError(("fill limit", key))
        if commission != RATE * abs(fill_qty) * price:
            raise ValueError(("commission mismatch", key))
    print(f"PASS outputs packets={len(packet_rows)} orders={len(order_rows)}")


def main(argv):
    if len(argv) != 3:
        print("STOP usage: verify_outputs.py INPUT_DIR OUTPUT_DIR", file=sys.stderr)
        return 2
    try:
        check(Path(argv[1]), Path(argv[2]))
    except (OSError, UnicodeError, csv.Error, KeyError, ValueError, ZeroDivisionError, OverflowError) as exc:
        print(f"STOP outputs: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
