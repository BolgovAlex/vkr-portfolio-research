"""Месячные стыки цен и проверка сохраненного счета R25 / Sol 2"""

import argparse
from collections import Counter
import csv
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import (
    CALENDAR, DAILY_SOURCE, END, ISSUE_COLS, SIGNAL_SOURCE,
    issue, lock, severity, verified_sources, write,
)
from pilot_check import DAILY_COLS, RIGHT_COLS, STATE_COLS, check_pilot
from windows import COVERAGE_COLS, LINK_COLS, check_r21, evaluate, grid, read_prices


INPUT_ERRORS = (ValueError, KeyError, TypeError, OSError, csv.Error)


def prices(root, windows, path, verified, log):
    if path not in verified:
        return {}
    try:
        return read_prices(root, windows, path)
    except (ImportError, *INPUT_ERRORS):
        issue(log, "STOP", path, "parquet_unavailable_or_schema")
        return {}


def results(root, output):
    spec = lock()
    issues = []
    verified = {
        group: verified_sources(root, spec[group], issues)
        for group in ("grid", "markets", "reference", "pilot", "rules")
    }
    windows, links, coverage = [], [], []
    refs = (0, 0)
    if len(verified["grid"]) == len(spec["grid"]):
        try:
            windows = grid(root, CALENDAR in verified["markets"])
        except INPUT_ERRORS as exc:
            issue(issues, "STOP", "grid", str(exc))
    if windows:
        marks = prices(root, windows, SIGNAL_SOURCE, verified["markets"], issues)
        closes = prices(root, windows, DAILY_SOURCE, verified["markets"], issues)
        links, coverage, rated_marks, rated_closes = evaluate(windows, marks, closes, issues)
        try:
            refs = check_r21(root, verified["reference"], rated_marks, rated_closes, issues)
        except INPUT_ERRORS:
            issue(issues, "STOP", "R21", "reference_schema")

    try:
        daily, states, rights, pilot = check_pilot(root, verified["reference"] | verified["pilot"], issues)
    except INPUT_ERRORS:
        daily, states, rights, pilot = [], [], [], {}
        issue(issues, "STOP", "pilot/nominal", "pilot_schema")

    last = [r for r in coverage if r["end"] == END]
    summary = {
        "status": severity(*(r["status"] for r in issues)),
        "input_hashes_verified": {group: len(paths) for group, paths in verified.items()},
        "windows": len(windows),
        "sessions": sum(len(w.days) for w in windows),
        "known_signal_keys": len(coverage),
        "start_marks": dict(Counter(r["start_mark_status"] for r in coverage)),
        "expected_closes": sum(r["expected_closes"] for r in coverage),
        "usable_closes": sum(r["usable_closes"] for r in coverage),
        "unknown_closes": sum(r["unknown_closes"] for r in coverage),
        "stopped_closes": sum(r["stopped_closes"] for r in coverage),
        "link_rows": len(links),
        "links": dict(Counter(r["status"] for r in links)),
        "reference_r21": {"marks": refs[0], "closes": refs[1]},
        "end_of_window": {
            "date": END, "next_signal": None, "keys": len(last),
            "closing_quotes": dict(Counter(r["end_close_status"] for r in last)),
        },
        "pilot": pilot,
        "issues": dict(Counter(r["status"] for r in issues)),
        "issue_reasons": dict(Counter(r["reason"] for r in issues)),
    }
    for name, fields, records in (
        ("links.csv", LINK_COLS, links), ("coverage.csv", COVERAGE_COLS, coverage),
        ("pilot_checks.csv", DAILY_COLS, daily), ("pilot_state.csv", STATE_COLS, states),
        ("pilot_rights.csv", RIGHT_COLS, rights), ("issues.csv", ISSUE_COLS, issues),
    ):
        write(output / name, fields, records)
    (output / "status.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                                        encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    return int(summary["status"] == "STOP")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True)
    return results(args.root, args.output)


if __name__ == "__main__":
    sys.exit(main())
