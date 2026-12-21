#!/usr/bin/env python3
"""Check complete packet outputs and exact fees without an archive oracle."""

import csv
import sys
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import packets
import r21_core as core
import run as candidate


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
    dates = core.calendar_dates(input_dir)
    expected_packages = set(candidate.expected_packets(dates))
    actual_packages = set(packets.unique(packet_rows, packets.PACKAGE))
    missing = expected_packages - actual_packages
    extra = actual_packages - expected_packages
    if missing:
        raise core.Problem("UNKNOWN", f"missing expected packet {min(missing)}")
    if extra:
        raise core.Problem("STOP", f"unexpected packet {min(extra)}")
    packets.verify(packet_rows, order_rows, fills=fills, expected_cost=costs)
    recalculated_fills, recalculated_costs, diagnostics, _, _ = candidate.compute(input_dir)
    problems = [row for row in diagnostics if row[3] in ("STOP", "UNKNOWN")]
    if problems:
        status = "STOP" if any(row[3] == "STOP" for row in problems) else "UNKNOWN"
        issue = next(row for row in problems if row[3] == status)
        raise core.Problem(status, f"{tuple(issue[:3])} {issue[4]}")
    expected_fills = packets.unique(recalculated_fills)
    expected_costs = packets.unique(recalculated_costs)
    order_by_key = packets.unique(order_rows)
    fill_by_key = packets.unique(fills)
    cost_by_key = packets.unique(costs)
    for key, order in order_by_key.items():
        fill, cost = fill_by_key[key], cost_by_key[key]
        expected_fill, expected_cost = expected_fills[key], expected_costs[key]
        try:
            order_qty = int(order["signed_order"])
            fill_qty = int(fill["archived_fill"])
            commission = Fraction(cost["commission_usd"])
            if fill_qty != int(expected_fill["archived_fill"]):
                raise ValueError("fill differs from conditional close")
            if fill_qty == 0:
                if fill["fill_price_usd"] or commission != 0:
                    raise ValueError("refusal price or commission")
                continue
            price = Fraction(fill["fill_price_usd"])
            expected_price = Fraction(expected_fill["fill_price_usd"])
            if price != expected_price or fill_qty != order_qty:
                raise ValueError("fill price or quantity differs from conditional close")
            if commission != Fraction(expected_cost["commission_usd"]) or commission != RATE * abs(fill_qty) * price:
                raise ValueError("commission mismatch")
        except (ValueError, ZeroDivisionError, OverflowError) as exc:
            raise ValueError((str(exc), key)) from exc
    print(f"PASS outputs packets={len(packet_rows)} orders={len(order_rows)}")


def main(argv):
    if len(argv) != 3:
        print("STOP usage: verify_outputs.py INPUT_DIR OUTPUT_DIR", file=sys.stderr)
        return 2
    try:
        check(Path(argv[1]), Path(argv[2]))
    except core.Problem as exc:
        print(f"{exc.status} outputs: {exc.reason}", file=sys.stderr)
        return 1 if exc.status == "STOP" else 2
    except (OSError, UnicodeError, csv.Error, KeyError, ValueError, ZeroDivisionError, OverflowError) as exc:
        print(f"STOP outputs: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
