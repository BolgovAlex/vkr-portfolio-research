#!/usr/bin/env python3
"""Prepare pinned order, calendar and signal-specific market inputs."""

import csv
import hashlib
import io
import sys
from pathlib import Path


SOURCES = {
    "research/hq_reviews/r20/prefix/archive_orders.csv": "adbc807c624d0ec8b1f82e09156c3c197a8bb997bcd2adcb5afc1e7f8d06c287",
    "research/hq_reviews/r20/prefix/calendar.csv": "3329901482e94b39564da635e467bf705964768b395d37dd34abfae957018a79",
    "research/hq_reviews/r21/market/2019-12-31/marks.csv": "65b63cac1487c36a55989965bf8345151ee5de3ccec769df127ea7fbd2ebc4b5",
    "research/hq_reviews/r21/market/2019-12-31/closes.csv": "1f5ac788282222eb242bf5db186d0681603c472b4ff810a023096ae3a5c070ed",
    "research/hq_reviews/r21/market/2020-01-31/marks.csv": "0560809ff0cc42943979e20b5ac29e98ae8b7d610bbb62e4b2028ef8d6f37233",
    "research/hq_reviews/r21/market/2020-01-31/closes.csv": "794dbb43c0172ff21061ab397cb2290b68eafdd01ad4b806c7dfed729c73f9fd",
}
SESSIONS = {"2019-12-31": "2020-01-02", "2020-01-31": "2020-02-03"}
CLOSE_FIELDS = ("date", "security_id", "close_usd", "status")


def filtered_closes(raw, date):
    text = raw.decode("utf-8")
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    if tuple(next(reader, ())) != CLOSE_FIELDS:
        raise ValueError(f"bad closes header for {date}")
    rows = []
    for row in reader:
        if len(row) != len(CLOSE_FIELDS):
            raise ValueError(f"bad closes row for {date} line {reader.line_num}")
        if row[0] == date:
            rows.append(row)
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(CLOSE_FIELDS)
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8")


def prepare(source, output):
    if output.exists():
        raise ValueError(f"output already exists: {output}")
    verified = {}
    for name, expected in SOURCES.items():
        raw = (source / name).read_bytes()
        actual = hashlib.sha256(raw).hexdigest()
        if actual != expected:
            raise ValueError(f"sha256 mismatch {name}: {actual}")
        verified[name] = raw
        print(f"PASS sha256 {name} {actual}")
    result = {
        "archive_orders.csv": verified["research/hq_reviews/r20/prefix/archive_orders.csv"],
        "calendar.csv": verified["research/hq_reviews/r20/prefix/calendar.csv"],
    }
    for signal, execution in SESSIONS.items():
        base = f"research/hq_reviews/r21/market/{signal}/"
        result[f"market/{signal}/marks.csv"] = verified[base + "marks.csv"]
        result[f"market/{signal}/closes.csv"] = filtered_closes(verified[base + "closes.csv"], execution)
    output.mkdir(parents=True, exist_ok=False)
    for name, raw in result.items():
        target = output / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
    print(f"PASS prepared files={len(result)} signals={len(SESSIONS)}")


def main(argv):
    if len(argv) != 3:
        print("STOP usage: prepare.py SOURCE_REPO NEW_INPUT_DIR", file=sys.stderr)
        return 2
    try:
        prepare(Path(argv[1]), Path(argv[2]))
    except (OSError, ValueError, UnicodeError, csv.Error) as exc:
        print(f"STOP {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
