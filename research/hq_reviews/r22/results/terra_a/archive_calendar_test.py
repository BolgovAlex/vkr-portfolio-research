#!/usr/bin/env python3
"""Check archive comparison against full-window substitution and bad prefix dates."""

import csv
import hashlib
import subprocess
import sys
import tempfile
from pathlib import Path


KEY = ("model", "signal", "execution", "security_id")
FILL_FIELDS = KEY + ("archived_fill", "fill_price_usd")
COST_FIELDS = KEY + ("commission_usd",)
SIGNAL_1, EXECUTION_1 = "2019-12-31", "2020-01-02"
SIGNAL_2, EXECUTION_2 = "2020-01-31", "2020-02-03"
K1 = ("H", SIGNAL_1, EXECUTION_1, "SYN.ARCH1")
K2 = ("M", SIGNAL_2, EXECUTION_2, "SYN.ARCH2")


def write(path, fields, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(fields)
        writer.writerows(rows)


def execute(script, prefix, full, calendar, archive, out):
    return subprocess.run([sys.executable, "-I", "-B", str(script), str(prefix), str(full),
                           str(calendar), str(archive / "archive_fills.csv"),
                           str(archive / "expected_cost.csv"), str(out)],
                          capture_output=True, text=True, timeout=15)


def run(script):
    print("compare_archive_sha256=" + hashlib.sha256(script.read_bytes()).hexdigest())
    failed = 0
    with tempfile.TemporaryDirectory(prefix="r22-archive-calendar-test-") as temp:
        root = Path(temp)
        prefix, full, archive = root / "prefix", root / "full", root / "reference"
        fills = [(*K1, 10, 10), (*K2, -5, 20)]
        costs = [(*K1, "0.03"), (*K2, "0.03")]
        write(prefix / "fills.csv", FILL_FIELDS, fills[:1])
        write(prefix / "expected_cost.csv", COST_FIELDS, costs[:1])
        write(full / "fills.csv", FILL_FIELDS, fills)
        write(full / "expected_cost.csv", COST_FIELDS, costs)
        write(archive / "archive_fills.csv", FILL_FIELDS, fills)
        write(archive / "expected_cost.csv", COST_FIELDS, costs)
        valid = [(SIGNAL_1,), (EXECUTION_1,), (SIGNAL_2,)]
        cases = (("valid_prefix_calendar", prefix, valid, 0),
                 ("full_as_prefix_with_full_calendar", full, valid + [(EXECUTION_2,)], 1),
                 ("non_iso_calendar_end", full, [(SIGNAL_1,), (EXECUTION_1,), ("zzz",)], 1),
                 ("excess_calendar_column", prefix, [*valid[:-1], (SIGNAL_2, "extra")], 1))
        for name, pr, calendar_rows, expected in cases:
            calendar, out = root / (name + ".csv"), root / name
            write(calendar, ("date",), calendar_rows)
            result = execute(script, pr, full, calendar, archive, out)
            report = (result.stdout + result.stderr).strip().replace(str(root), "<fixture>")
            good = result.returncode == expected and (out.is_dir() if expected == 0 else not out.exists())
            if expected:
                good = good and "STOP" in report and "calendar" in report.lower()
            failed += not good
            print(f"{name} {'PASS' if good else 'FAIL'} exit={result.returncode} outputs={out.exists()} {report}")
    print(f"FAILURES={failed}")
    return bool(failed)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: r22_archive_calendar_test.py COMPARE_ARCHIVE_SCRIPT")
    sys.exit(run(Path(sys.argv[1]).resolve(strict=True)))
