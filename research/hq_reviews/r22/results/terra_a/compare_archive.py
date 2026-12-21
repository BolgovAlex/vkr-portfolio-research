#!/usr/bin/env python3
"""Compare previously frozen R22 outputs with the separately opened R20 archive."""

import csv
import json
import sys
from collections import Counter
from datetime import date
from fractions import Fraction
from pathlib import Path


KEY = ("model", "signal", "execution", "security_id")
FILL_FIELDS = KEY + ("archived_fill", "fill_price_usd")
COST_FIELDS = KEY + ("commission_usd",)
COMPARE_FIELDS = KEY + ("model_fill", "archive_fill", "model_price", "archive_price", "model_cost", "archive_cost", "comparison")


def table(path, fields):
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle, strict=True)
        if reader.fieldnames != list(fields):
            raise ValueError(f"{path.name}: invalid header")
        result = {}
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f"{path.name}: malformed row near line {reader.line_num}")
            key = tuple(row[name] for name in KEY)
            if key in result or any(not item for item in key):
                raise ValueError(f"{path.name}: duplicate or empty key {key}")
            result[key] = row
        return result


def values(fill, cost, key):
    try:
        amount = Fraction(fill["archived_fill"])
        if amount.denominator != 1:
            raise ValueError("noninteger fill")
        price = Fraction(fill["fill_price_usd"]) if fill["fill_price_usd"] else None
        commission = Fraction(cost["commission_usd"])
        if amount and (price is None or price <= 0):
            raise ValueError("missing or invalid price")
        if not amount and (price is not None or commission != 0):
            raise ValueError("invalid explicit refusal")
        return amount.numerator, price, commission
    except (ValueError, ZeroDivisionError, OverflowError) as exc:
        raise ValueError((str(exc), key)) from exc


def compare(output, archive_fills, archive_costs, cutoff=None):
    fills, costs = table(output / "fills.csv", FILL_FIELDS), table(output / "expected_cost.csv", COST_FIELDS)
    if fills.keys() != costs.keys():
        raise ValueError(("output fill/cost keys", min(fills.keys() ^ costs.keys())))
    ref_keys = {key for key in archive_fills if cutoff is None or key[2] <= cutoff}
    rows = []
    for key in sorted(fills.keys() | ref_keys, key=lambda x: (x[2], x[1], x[0], x[3])):
        model = values(fills[key], costs[key], key) if key in fills else None
        archive = values(archive_fills[key], archive_costs[key], key) if key in ref_keys else None
        status = "OUTPUT_MISSING" if model is None else "ARCHIVE_MISSING" if archive is None else "MATCH" if model == archive else "DIFFERENT"
        printable = lambda x, index: "" if x is None or x[index] is None else str(x[index])
        rows.append(key + (printable(model, 0), printable(archive, 0), printable(model, 1), printable(archive, 1),
                           printable(model, 2), printable(archive, 2), status))
    return rows


def run(prefix, full, calendar, archive_fills_file, archive_cost_file, output):
    with calendar.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle, strict=True)
        if reader.fieldnames != ["date"]:
            raise ValueError("prefix calendar header")
        dates = []
        for row in reader:
            if None in row or row.get("date") is None:
                raise ValueError(f"prefix calendar malformed near line {reader.line_num}")
            value = row["date"]
            try:
                parsed = date.fromisoformat(value)
            except ValueError as exc:
                raise ValueError(f"prefix calendar invalid ISO date {value!r}") from exc
            if parsed.isoformat() != value:
                raise ValueError(f"prefix calendar invalid ISO date {value!r}")
            dates.append(value)
    if not dates or dates != sorted(set(dates)):
        raise ValueError("prefix calendar empty, duplicated or unsorted")
    if dates[0] != "2019-12-31" or dates[-1] != "2020-01-31":
        raise ValueError("prefix calendar boundary must be 2019-12-31 to 2020-01-31")
    fills, costs = table(archive_fills_file, FILL_FIELDS), table(archive_cost_file, COST_FIELDS)
    if fills.keys() != costs.keys():
        raise ValueError(("archive fill/cost keys", min(fills.keys() ^ costs.keys())))
    tables = {"prefix": compare(prefix, fills, costs, dates[-1]), "full": compare(full, fills, costs)}
    totals = {name: dict(sorted(Counter(row[-1] for row in rows).items())) for name, rows in tables.items()}
    status = "STOP" if any(label != "MATCH" for counts in totals.values() for label in counts) else "PASS"
    output.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        with (output / (name + "_comparison.csv")).open("x", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle, lineterminator="\n")
            writer.writerow(COMPARE_FIELDS)
            writer.writerows(rows)
    summary = {"status": status, "prefix_cutoff": dates[-1], "counts": totals}
    (output / "summary.json").write_text(json.dumps(summary, sort_keys=True) + "\n", encoding="utf-8")
    print(f"{status} archive prefix={totals['prefix']} full={totals['full']}")
    return 1 if status != "PASS" else 0


def main(argv):
    if len(argv) != 7:
        print("STOP usage: compare_archive.py PREFIX_OUT FULL_OUT PREFIX_CALENDAR ARCHIVE_FILLS ARCHIVE_COST NEW_OUTPUT", file=sys.stderr)
        return 2
    try:
        return run(*(Path(value) for value in argv[1:]))
    except (OSError, UnicodeError, csv.Error, KeyError, ValueError, ZeroDivisionError, OverflowError) as exc:
        print(f"STOP archive comparison: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
