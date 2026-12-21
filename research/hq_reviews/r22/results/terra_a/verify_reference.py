#!/usr/bin/env python3
"""Verify archive reference files against the separately supplied R20 manifest."""

import csv
import hashlib
import sys
from pathlib import Path


NAMES = ("archive_fills.csv", "expected_cost.csv")


def verify(manifest, directory):
    with manifest.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle, strict=True)
        if reader.fieldnames != ["path", "rows_or_top_keys", "sha256"]:
            raise ValueError("reference manifest header")
        rows = list(reader)
    for name in NAMES:
        matches = [row for row in rows if row.get("path") == name]
        if len(matches) != 1 or not matches[0].get("sha256"):
            raise ValueError(f"reference manifest entry: {name}")
        expected = matches[0]["sha256"]
        actual = hashlib.sha256((directory / name).read_bytes()).hexdigest()
        if actual != expected:
            raise ValueError(f"reference SHA mismatch: {name}")
        print(f"PASS reference SHA {name} {actual}")


def main(argv):
    if len(argv) != 3:
        print("STOP usage: verify_reference.py REFERENCE_MANIFEST ARCHIVE_DIR", file=sys.stderr)
        return 2
    try:
        verify(Path(argv[1]), Path(argv[2]))
    except (OSError, UnicodeError, csv.Error, KeyError, ValueError) as exc:
        print(f"STOP reference: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
