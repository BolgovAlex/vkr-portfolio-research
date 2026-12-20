#!/usr/bin/env python3
"""Compare the frozen R21 conditional answer with the R20 archive after freezing."""

import csv
import hashlib
import io
import json
import sys
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path


KEY = ("model", "signal", "execution", "security_id")
FIELDS = KEY + ("archived_fill", "fill_price_usd")
RESULT_FIELDS = KEY + ("conditional_fill", "archive_fill", "conditional_price", "archive_price", "comparison")
ANSWER_SHA = "b3585babdacf788d3a7da9d0e3e908ad49e52b6c0df63e94d107c9c713c8ca48"
ARCHIVE_SHA = "bace5bcf8806b601e24b77285ef5563a476ff5f463e1985585cf31bbe2f20cf7"


def verified(path, expected):
    raw = path.read_bytes()
    actual = hashlib.sha256(raw).hexdigest()
    if actual != expected:
        raise ValueError(f"sha256 mismatch {path.name}: {actual}")
    return raw


def table(raw, label):
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8"), newline=""), strict=True)
    if reader.fieldnames != list(FIELDS):
        raise ValueError(f"{label}: invalid header")
    result = {}
    for row in reader:
        key = tuple(row.get(field) for field in KEY)
        if None in row or any(value is None for value in row.values()) or any(not item for item in key):
            raise ValueError(f"{label}: malformed row {key}")
        if key in result:
            raise ValueError(f"{label}: duplicate key {key}")
        amount = Fraction(row["archived_fill"])
        if amount.denominator != 1:
            raise ValueError(f"{label}: noninteger fill {key}")
        price = Fraction(row["fill_price_usd"]) if row["fill_price_usd"] else None
        if amount != 0 and (price is None or price <= 0):
            raise ValueError(f"{label}: missing or invalid execution price {key}")
        result[key] = (amount.numerator, price)
    return result


def compare(answer, archive):
    rows = []
    for key in sorted(answer.keys() | archive.keys(), key=lambda x: (x[2], x[1], x[0], x[3])):
        left = answer.get(key)
        right = archive.get(key)
        if left is None:
            label = "ANSWER_MISSING"
        elif right is None:
            label = "ARCHIVE_MISSING"
        elif left == right:
            label = "MATCH"
        elif left[0] != right[0] and left[1] != right[1]:
            label = "DIFFERENT_BOTH"
        elif left[0] != right[0]:
            label = "DIFFERENT_QUANTITY"
        else:
            label = "DIFFERENT_PRICE"
        rows.append(key + (str(left[0]) if left else "", str(right[0]) if right else "",
                           str(left[1]) if left and left[1] is not None else "",
                           str(right[1]) if right and right[1] is not None else "", label))
    return rows


def run(answer_path, archive_path, output):
    answer = table(verified(answer_path, ANSWER_SHA), "answer")
    archive = table(verified(archive_path, ARCHIVE_SHA), "archive")
    rows = compare(answer, archive)
    counts = dict(sorted(Counter(row[-1] for row in rows).items()))
    books = defaultdict(Counter)
    for row in rows:
        books[row[0]][row[-1]] += 1
    incomplete = any(row[-1] in ("ANSWER_MISSING", "ARCHIVE_MISSING") for row in rows)
    summary = {"status": "UNKNOWN" if incomplete else "PASS", "counts": counts,
               "answer_keys": len(answer), "archive_keys": len(archive),
               "by_book": {book: dict(sorted(values.items())) for book, values in sorted(books.items())},
               "answer_sha256": ANSWER_SHA, "archive_sha256": ARCHIVE_SHA}
    output.mkdir(parents=True, exist_ok=False)
    with (output / "comparison.csv").open("x", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(RESULT_FIELDS)
        writer.writerows(rows)
    (output / "comparison.json").write_text(json.dumps(summary, sort_keys=True) + "\n", encoding="utf-8")
    print(f"{summary['status']} answer={len(answer)} archive={len(archive)} counts={counts}")
    return 2 if incomplete else 0


def main(argv):
    if len(argv) != 4:
        print("STOP usage: compare.py FROZEN_FILLS ARCHIVE_FILLS NEW_OUTPUT", file=sys.stderr)
        return 2
    try:
        return run(Path(argv[1]), Path(argv[2]), Path(argv[3]))
    except (OSError, UnicodeError, csv.Error, ValueError, ZeroDivisionError, OverflowError) as exc:
        print(f"STOP comparison: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
