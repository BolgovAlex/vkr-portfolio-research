#!/usr/bin/env python3
"""Independent exact comparison of frozen R22 output with the R20 archive."""

import csv
import hashlib
import io
import sys
from collections import Counter
from datetime import date
from fractions import Fraction
from pathlib import Path


KEY = ("model", "signal", "execution", "security_id")
FILL = KEY + ("archived_fill", "fill_price_usd")
COST = KEY + ("commission_usd",)
BOOKS = ("H", "B", "M")
SOURCE_SHA = {
    "calendar.csv": "3329901482e94b39564da635e467bf705964768b395d37dd34abfae957018a79",
    "archive_fills.csv": "bace5bcf8806b601e24b77285ef5563a476ff5f463e1985585cf31bbe2f20cf7",
    "expected_cost.csv": "56d95f28f6cf8232d7a3c818eaf25cf7ff5fba2a0bc23e91a0e282ce7a34d0ef",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify_source(directory):
    for name, expected in SOURCE_SHA.items():
        actual = hashlib.sha256((directory / name).read_bytes()).hexdigest()
        require(actual == expected, f"source SHA mismatch: {name}")


def calendar(path, cutoff):
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle, strict=True)
        require(reader.fieldnames == ["date"], "calendar header")
        days = []
        for row in reader:
            require(None not in row and row["date"], "malformed calendar")
            value = date.fromisoformat(row["date"])
            require(value.isoformat() == row["date"], "calendar date")
            days.append(value)
    require(days and all(a < b for a, b in zip(days, days[1:])), "calendar ordering")
    selected = [day.isoformat() for day in days if day <= date.fromisoformat(cutoff)]
    require(selected and selected[0] == "2019-12-31" and selected[-1] == cutoff, "calendar boundaries")
    return selected


def table(path, fields, allowed=None):
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle, strict=True)
        require(reader.fieldnames == list(fields), f"{path.name}: header")
        rows = {}
        for row in reader:
            execution = row.get("execution")
            if allowed is not None and execution not in allowed:
                continue
            require(None not in row and all(value is not None for value in row.values()),
                    f"{path.name}: malformed row {reader.line_num}")
            key = tuple(row[name] for name in KEY)
            require(all(key) and key[0] in BOOKS and key not in rows,
                    f"{path.name}: invalid or duplicate key {key}")
            rows[key] = row
        return rows


def integer(value, label, key):
    number = Fraction(value)
    require(number.denominator == 1, f"{label}: noninteger {key}")
    return number.numerator


def fill(row, key):
    quantity = integer(row["archived_fill"], "fill", key)
    price = Fraction(row["fill_price_usd"]) if row["fill_price_usd"] else None
    if quantity == 0:
        require(price is None, f"zero fill has a price {key}")
    else:
        require(price is not None and price > 0, f"nonpositive or missing fill price {key}")
    return quantity, price


def csv_bytes(fields, rows):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8")


def prepare_prefix(source, target):
    verify_source(source)
    days = calendar(source / "calendar.csv", "2020-01-31")
    fills = table(source / "archive_fills.csv", FILL, set(days))
    costs = table(source / "expected_cost.csv", COST, set(days))
    require(fills.keys() == costs.keys() and len(fills) == 30, "prefix reference keys")
    target.mkdir(parents=True, exist_ok=False)
    data = {
        "calendar.csv": csv_bytes(("date",), [{"date": day} for day in days]),
        "archive_fills.csv": csv_bytes(FILL, fills.values()),
        "expected_cost.csv": csv_bytes(COST, costs.values()),
    }
    for name, raw in data.items():
        (target / name).write_bytes(raw)
        print(f"prefix_reference_sha256 {name} {hashlib.sha256(raw).hexdigest()}")
    print("PASS prefix reference cutoff=2020-01-31 rows=30")


def check(label, output, source):
    if label == "full":
        verify_source(source)
    end = "2020-01-31" if label == "prefix" else "2020-02-03"
    days = set(calendar(source / "calendar.csv", end))
    actual_fills = table(output / "fills.csv", FILL)
    actual_costs = table(output / "expected_cost.csv", COST)
    reference_fills = table(source / "archive_fills.csv", FILL, days)
    reference_costs = table(source / "expected_cost.csv", COST, days)
    require(actual_fills.keys() == actual_costs.keys() == reference_fills.keys() == reference_costs.keys(),
            f"{label}: key sets differ")
    require(len(actual_fills) == (30 if label == "prefix" else 67), f"{label}: unexpected size")
    books = Counter()
    for key in actual_fills:
        require(key[2] in days, f"{label}: execution outside calendar {key}")
        require(fill(actual_fills[key], key) == fill(reference_fills[key], key), f"{label}: fill mismatch {key}")
        require(Fraction(actual_costs[key]["commission_usd"]) == Fraction(reference_costs[key]["commission_usd"]),
                f"{label}: commission mismatch {key}")
        books[key[0]] += 1
    print(f"PASS independent archive {label} {len(actual_fills)}/{len(reference_fills)}")
    print(" ".join(f"{book}={books[book]}" for book in BOOKS))


def compare(prefix, full):
    pf = table(prefix / "fills.csv", FILL)
    pc = table(prefix / "expected_cost.csv", COST)
    ff = table(full / "fills.csv", FILL)
    fc = table(full / "expected_cost.csv", COST)
    require(pf.keys() == pc.keys() and ff.keys() == fc.keys(), "fill and cost key sets differ")
    require(len(pf) == 30 and len(ff) == 67 and pf.keys() <= ff.keys(), "shared key sets")
    for key in pf:
        require(key[2] <= "2020-01-31", f"late prefix execution {key}")
        require(fill(pf[key], key) == fill(ff[key], key), f"shared fill mismatch {key}")
        require(Fraction(pc[key]["commission_usd"]) == Fraction(fc[key]["commission_usd"]),
                f"shared cost mismatch {key}")
    print(f"PASS independent prefix/full {len(pf)}/30")


def main(argv):
    if len(argv) == 4 and argv[1] == "prepare-prefix":
        prepare_prefix(Path(argv[2]), Path(argv[3]))
    elif len(argv) == 5 and argv[1] == "check" and argv[2] in ("prefix", "full"):
        check(argv[2], Path(argv[3]), Path(argv[4]))
    elif len(argv) == 4 and argv[1] == "compare":
        compare(Path(argv[2]), Path(argv[3]))
    else:
        raise ValueError("usage: prepare-prefix REFERENCE NEW_DIR | check prefix|full OUTPUT REFERENCE | compare PREFIX_OUTPUT FULL_OUTPUT")


if __name__ == "__main__":
    try:
        main(sys.argv)
    except (OSError, UnicodeError, csv.Error, KeyError, ValueError, ZeroDivisionError, OverflowError) as error:
        sys.exit(f"STOP independent archive: {error}")
