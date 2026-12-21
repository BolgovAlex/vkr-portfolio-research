#!/usr/bin/env python3
"""Check that prefix outcomes match corresponding full-window outcomes."""

import csv
import sys
from fractions import Fraction
from pathlib import Path


KEY = ("model", "signal", "execution", "security_id")
FIELDS = {"fills.csv": ("archived_fill", "fill_price_usd"), "expected_cost.csv": ("commission_usd",)}


def table(path, values):
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle, strict=True)
        if reader.fieldnames != list(KEY + values):
            raise ValueError(f"{path.name}: invalid header")
        rows = {}
        for row in reader:
            if None in row or any(v is None for v in row.values()):
                raise ValueError(f"{path.name}: malformed row")
            key = tuple(row[name] for name in KEY)
            if key in rows or any(not item for item in key):
                raise ValueError(f"{path.name}: duplicate or empty key {key}")
            rows[key] = tuple(Fraction(row[name]) if row[name] else None for name in values)
        return rows


def check(prefix, full):
    for name, values in FIELDS.items():
        early, complete = table(prefix / name, values), table(full / name, values)
        missing = early.keys() - complete.keys()
        if missing:
            raise ValueError(f"{name}: missing full key {min(missing)}")
        differences = [key for key in early if early[key] != complete[key]]
        if differences:
            raise ValueError(f"{name}: different value {min(differences)}")
        print(f"PASS {name} prefix={len(early)} full={len(complete)} common={len(early)}")


def main(argv):
    if len(argv) != 3:
        print("STOP usage: overlap.py PREFIX_OUTPUT FULL_OUTPUT", file=sys.stderr)
        return 2
    try:
        check(Path(argv[1]), Path(argv[2]))
    except (OSError, UnicodeError, csv.Error, KeyError, ValueError, ZeroDivisionError, OverflowError) as exc:
        print(f"STOP overlap: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
