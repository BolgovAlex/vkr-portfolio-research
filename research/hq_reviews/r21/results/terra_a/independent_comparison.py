#!/usr/bin/env python3
"""Verify the frozen R21 conditional answer and the separate R20 archive comparison."""

import csv
import hashlib
import io
import json
import sys
from collections import Counter
from fractions import Fraction
from pathlib import Path


FILL_COLUMNS = ("model", "signal", "execution", "security_id", "archived_fill", "fill_price_usd")
COMPARISON_COLUMNS = FILL_COLUMNS[:4] + (
    "conditional_fill", "archive_fill", "conditional_price", "archive_price", "comparison"
)
ANSWER_SHA = "b3585babdacf788d3a7da9d0e3e908ad49e52b6c0df63e94d107c9c713c8ca48"
ARCHIVE_SHA = "bace5bcf8806b601e24b77285ef5563a476ff5f463e1985585cf31bbe2f20cf7"
BOOK_COUNTS = {"B": 20, "H": 24, "M": 23}
SESSIONS = {"2019-12-31": "2020-01-02", "2020-01-31": "2020-02-03"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def table(file, header, checksum=None):
    raw = file.read_bytes()
    if checksum:
        require(hashlib.sha256(raw).hexdigest() == checksum, f"{file.name} SHA-256")
    reader = csv.reader(io.StringIO(raw.decode("utf-8"), newline=""), strict=True)
    require(tuple(next(reader, ())) == header, f"{file.name} header")
    rows = {}
    for row in reader:
        key = tuple(row[:4])
        require(len(row) == len(header), f"{file.name} row length {key}")
        require(all(key) and key not in rows, f"{file.name} invalid or duplicate {key}")
        require(key[0] in BOOK_COUNTS and SESSIONS.get(key[1]) == key[2],
                f"{file.name} book or dates {key}")
        rows[key] = row[4:]
    return rows


def fill_value(row, key):
    quantity = Fraction(row[0])
    price = Fraction(row[1]) if row[1] else None
    require(quantity.denominator == 1, f"noninteger quantity {key}")
    require(not quantity or (price is not None and price > 0), f"nonpositive execution price {key}")
    return quantity.numerator, price


def check(answer_file, archive_file, comparison_dir):
    answer = table(answer_file, FILL_COLUMNS, ANSWER_SHA)
    archive = table(archive_file, FILL_COLUMNS, ARCHIVE_SHA)
    report = table(comparison_dir / "comparison.csv", COMPARISON_COLUMNS)
    require(answer.keys() == archive.keys() == report.keys(),
            f"missing keys {sorted((answer.keys() ^ archive.keys()) | (answer.keys() ^ report.keys()))}")
    by_book = Counter(k[0] for k in answer)
    require(by_book == BOOK_COUNTS, "book sizes")
    require(list(report) == sorted(report, key=lambda key: (key[2], key[1], key[0], key[3])),
            "comparison chronology")
    signs = Counter()
    for key in answer:
        conditional = fill_value(answer[key], key)
        archived = fill_value(archive[key], key)
        item = report[key]
        require(conditional == archived, f"quantity or price difference {key}")
        require(fill_value((item[0], item[2]), key) == conditional
                and fill_value((item[1], item[3]), key) == archived and item[4] == "MATCH",
                f"comparison row difference {key}")
        signs["positive" if conditional[0] > 0 else "negative" if conditional[0] < 0 else "zero"] += 1
    summary = json.loads((comparison_dir / "comparison.json").read_text(encoding="utf-8"))
    require(summary == {"status": "PASS", "counts": {"MATCH": len(answer)},
                        "answer_keys": len(answer), "archive_keys": len(archive),
                        "by_book": {book: {"MATCH": count} for book, count in by_book.items()},
                        "answer_sha256": ANSWER_SHA, "archive_sha256": ARCHIVE_SHA},
            "comparison summary")
    print(f"PASS independent archive comparison {len(answer)}/{len(archive)}")
    print(" ".join(f"{book}={by_book[book]}" for book in BOOK_COUNTS))
    print(" ".join(f"{name}={signs[name]}" for name in ("positive", "negative", "zero")))


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit("STOP usage: independent_comparison.py FROZEN_FILLS ARCHIVE_FILLS COMPARISON_DIR")
    try:
        check(*(Path(arg) for arg in sys.argv[1:]))
    except (ValueError, KeyError, ArithmeticError, csv.Error, OSError) as exc:
        sys.exit(f"STOP {exc}")
