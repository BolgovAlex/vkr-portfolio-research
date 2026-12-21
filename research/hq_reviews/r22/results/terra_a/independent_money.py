#!/usr/bin/env python3
"""Independent exact monetary check of fixed R22 inputs and outputs."""

import csv
import sys
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path


KEY = ("model", "signal", "execution", "security_id")
ORDER = KEY + ("held_at_signal", "signed_order", "signal_mark_usd", "order_limit_usd")
FILL = KEY + ("archived_fill", "fill_price_usd")
COST = KEY + ("commission_usd",)
BOOKS = ("H", "B", "M")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def table(path, fields):
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle, strict=True)
        require(reader.fieldnames == list(fields), f"{path.name}: header")
        rows = {}
        for row in reader:
            require(None not in row and all(value is not None for value in row.values()),
                    f"{path.name}: row shape at {reader.line_num}")
            key = tuple(row[name] for name in KEY)
            require(all(key) and key not in rows, f"{path.name}: invalid or duplicate key {key}")
            require(key[0] in BOOKS, f"{path.name}: unexpected book {key}")
            rows[key] = row
        return rows


def integer(value, label, key):
    number = Fraction(value)
    require(number.denominator == 1, f"{label}: noninteger {key}")
    return number.numerator


def fill_values(row, key):
    quantity = integer(row["archived_fill"], "fill", key)
    price = Fraction(row["fill_price_usd"]) if row["fill_price_usd"] else None
    if quantity == 0:
        require(price is None, f"zero fill has a price {key}")
    else:
        require(price is not None and price > 0, f"fill price absent or nonpositive {key}")
    return quantity, price


def check(label, input_dir, output_dir):
    orders = table(input_dir / "orders.csv", ORDER)
    fills = table(output_dir / "fills.csv", FILL)
    costs = table(output_dir / "expected_cost.csv", COST)
    require(orders.keys() == fills.keys() == costs.keys(), "order, fill and commission key sets differ")
    counts = defaultdict(Counter)
    totals = defaultdict(Fraction)
    for key, order in orders.items():
        quantity, price = fill_values(fills[key], key)
        order_quantity = integer(order["signed_order"], "order", key)
        require(order_quantity != 0, f"zero order {key}")
        require(quantity in (0, order_quantity), f"wrong direction or amount {key}")
        if quantity:
            limit = Fraction(order["order_limit_usd"])
            require((price <= limit if quantity > 0 else price >= limit), f"fill outside limit {key}")
        commission = Fraction(costs[key]["commission_usd"])
        expected = Fraction(abs(quantity), 1) * (price or Fraction(0)) * Fraction(3, 10_000)
        require(commission == expected, f"commission mismatch {key}: {commission} vs {expected}")
        counts[key[0]]["rows"] += 1
        counts[key[0]]["buy" if quantity > 0 else "sell" if quantity < 0 else "refusal"] += 1
        totals[key[0]] += commission
    require(len(orders) == (30 if label == "prefix" else 67), f"{label}: unexpected order count {len(orders)}")
    print(f"PASS independent money {label} {len(orders)}/{len(costs)}")
    for book in BOOKS:
        c = counts[book]
        print(f"{label} {book} rows={c['rows']} buy={c['buy']} sell={c['sell']} refusal={c['refusal']} commission_usd={totals[book]}")


def compare(prefix_dir, full_dir):
    p_fills, f_fills = table(prefix_dir / "fills.csv", FILL), table(full_dir / "fills.csv", FILL)
    p_costs, f_costs = table(prefix_dir / "expected_cost.csv", COST), table(full_dir / "expected_cost.csv", COST)
    require(p_fills.keys() == p_costs.keys(), "prefix fill and cost keys differ")
    require(f_fills.keys() == f_costs.keys(), "full fill and cost keys differ")
    require(len(p_fills) == 30 and len(f_fills) == 67 and p_fills.keys() <= f_fills.keys(),
            "prefix/full key relationship")
    counts = Counter()
    for key in p_fills:
        require(fill_values(p_fills[key], key) == fill_values(f_fills[key], key), f"fill differs {key}")
        require(Fraction(p_costs[key]["commission_usd"]) == Fraction(f_costs[key]["commission_usd"]), f"commission differs {key}")
        counts[key[0]] += 1
    print(f"PASS shared prefix/full {len(p_fills)}/30")
    print(" ".join(f"{book}={counts[book]}" for book in BOOKS))


def main(argv):
    if len(argv) == 5 and argv[1] == "check" and argv[2] in ("prefix", "full"):
        check(argv[2], Path(argv[3]), Path(argv[4]))
    elif len(argv) == 4 and argv[1] == "compare":
        compare(Path(argv[2]), Path(argv[3]))
    else:
        raise ValueError("usage: check prefix|full INPUT_DIR OUTPUT_DIR | compare PREFIX_OUTPUT FULL_OUTPUT")


if __name__ == "__main__":
    try:
        main(sys.argv)
    except (OSError, UnicodeError, csv.Error, KeyError, ValueError, ZeroDivisionError, OverflowError) as error:
        sys.exit(f"STOP independent money: {error}")
