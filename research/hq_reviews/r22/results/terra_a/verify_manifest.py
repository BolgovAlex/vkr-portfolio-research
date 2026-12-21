#!/usr/bin/env python3
"""Verify a packet file against an independently supplied trusted manifest."""

import csv
import hashlib
import sys
from pathlib import Path


def verify(packet_file, manifest_file, role, name):
    with manifest_file.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle, strict=True)
        if reader.fieldnames != ["role", "file", "sha256"]:
            raise ValueError("invalid trusted manifest header")
        matches = []
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f"malformed trusted manifest row {(row.get('role'), row.get('file'))}")
            if row["role"] == role and row["file"] == name:
                matches.append(row)
    if len(matches) != 1:
        raise ValueError(f"trusted manifest entry not unique: {(role, name)}")
    expected = matches[0]["sha256"]
    if len(expected) != 64 or any(c not in "0123456789abcdef" for c in expected):
        raise ValueError(f"invalid trusted SHA: {(role, name)}")
    actual = hashlib.sha256(packet_file.read_bytes()).hexdigest()
    if actual != expected:
        raise ValueError(f"packet SHA mismatch: {(role, name)}")
    print(f"PASS packet SHA {(role, name)} {actual}")


def main(argv):
    if len(argv) != 5:
        print("STOP usage: verify_manifest.py PACKETS_CSV TRUSTED_MANIFEST ROLE RELATIVE_FILE", file=sys.stderr)
        return 2
    try:
        verify(Path(argv[1]), Path(argv[2]), argv[3], argv[4])
    except (OSError, UnicodeError, csv.Error, KeyError, ValueError) as exc:
        print(f"STOP manifest: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
