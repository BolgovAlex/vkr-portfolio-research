"""Воспроизводит сверку закрытия и отметки по разрешенной описи R86"""

import argparse
import csv
import hashlib
import json
import sys
from bisect import bisect_left
from collections import defaultdict
from fractions import Fraction
from pathlib import Path


if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from analysis import (PHASES, StudyStop, cents, close_runs, gap_rows, independent_queue, key, number, paired_observations,
                      quote_index, require, unique)
from report import describe, section


BASE_SHA = "908e0b2ae70ff365adea33568d6360745e4c7537"
MANIFEST_SHA = "e833107bf62ea67c0d51b7b18643afb4d7a2056c5fc0bb340cbfd5af1e7675fc"
HUB = Path("research/hq_reviews")
YEARS = ("2019", "2021")


def _input_bytes(root, relative):
    try:
        return (root / relative).read_bytes()
    except OSError as error:
        raise StudyStop(relative, "INPUT_UNAVAILABLE") from error


def verify_inputs(root):
    manifest_path = "research/hq_reviews/r86/sol_4.sha256"
    manifest = _input_bytes(root, manifest_path)
    require(hashlib.sha256(manifest).hexdigest() == MANIFEST_SHA, manifest_path, "MANIFEST_CHANGED")
    for line in manifest.decode("utf-8").splitlines():
        expected, relative = line.split("  ", 1)
        require(hashlib.sha256(_input_bytes(root, relative)).hexdigest() == expected, relative, "INPUT_HASH_MISMATCH")


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def write_csv(path, rows):
    ordered = sorted(rows, key=lambda row: key(row, row.get("phase", "")))
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=ordered[0].keys(), lineterminator="\n")
        writer.writeheader()
        for row in ordered:
            writer.writerow({name: number(value) if isinstance(value, Fraction) else value for name, value in row.items()})


def quote_calendar(root):
    shared = root / HUB / "r82/shared"
    rows = read_csv(shared / "calendar.csv")
    schedule = read_csv(shared / "schedule.csv")
    mark_rows = read_csv(shared / "marks.csv")
    closes, marks, sessions = {}, {}, {}
    for year in YEARS:
        dates = [row["date"] for row in rows if row["year"] == year and row["trading"] == "1"]
        signals = [row["date"] for row in rows if row["year"] == year and row["signal"] == "1"]
        windows = [row for row in schedule if row["year"] == year]
        anchor = f"{int(year)-1}-12-31"
        require(len(dates) == 253 and dates == sorted(set(dates)) and dates[0] == anchor, year, "INVALID_TRADING_CALENDAR")
        require(len(signals) == 12 and signals[0] == anchor and [row["signal"] for row in windows] == signals,
                year, "INVALID_SIGNAL_CALENDAR")
        for i, row in enumerate(windows):
            first = dates[bisect_left(dates, signals[i]) + 1]
            end = signals[i + 1] if i + 1 < len(signals) else dates[-1]
            require((row["slot"], row["next_session"], row["end"]) == (str(i + 1), first, end), row["signal"], "INVALID_WINDOW")
        mark_index = quote_index((row for row in mark_rows if row["year"] == year), "MARK")
        close_rows = read_csv(root / HUB / "r80/panel" / f"closes_{year}.csv")
        require(all(row["year"] == year for row in close_rows), year, "FOREIGN_YEAR_IN_CLOSE")
        close_index = quote_index(close_rows, "CLOSE")
        _check_quote_frames(year, dates, signals, mark_index, close_index)
        marks.update(mark_index)
        closes.update(close_index)
        sessions[year] = dates[1:]
    return closes, marks, sessions


def _check_quote_frames(year, dates, signals, marks, closes):
    close_by_day, mark_by_day = defaultdict(dict), defaultdict(dict)
    for phase, index, groups in (("CLOSE", closes, close_by_day), ("MARK", marks, mark_by_day)):
        for (_, day, code), row in index.items():
            groups[day][code] = row
            if phase == "CLOSE":
                slot = bisect_left(signals, day) - 1
                require(slot >= 0 and row["signal"] == signals[slot], key(row, phase), "CLOSE_SIGNAL_NOT_STRICTLY_BEFORE_DATE")
    require(set(mark_by_day) == set(signals) and set(close_by_day) == set(dates[1:]), year, "QUOTE_FRAME_CALENDAR_MISMATCH")
    possible = set()
    active = {}
    for signal in signals:
        marks_today = mark_by_day[signal]
        ranked = {code: row["ordinal"] for code, row in marks_today.items() if row["ordinal"]}
        require(len(ranked) == 16 and set(ranked.values()) == {str(rank) for rank in range(1, 17)}, signal, "INVALID_MARK_RANKS")
        possible.update(ranked)
        require(set(marks_today) == possible, signal, "MARK_CUMULATIVE_SET_MISMATCH")
        active[signal] = ranked, frozenset(possible)
    for date, rows in close_by_day.items():
        ranked, cumulative = active[signals[bisect_left(signals, date) - 1]]
        require(set(rows) == cumulative and {code: row["ordinal"] for code, row in rows.items() if row["ordinal"]} == ranked,
                date, "CLOSE_ROSTER_MISMATCH")


def approved_projection(root, closes, marks):
    hub = root / HUB
    price_keys = {key(row, phase) for phase, index in (("CLOSE", closes), ("MARK", marks)) for row in index.values()}
    unknown_keys = {key(row, phase) for phase, index in (("CLOSE", closes), ("MARK", marks))
                    for row in index.values() if row["price"] is None}
    prior = unique(read_csv(hub / "r85/results/sol_2/output/coverage.csv"), lambda row: key(row, row["phase"]))
    gaps = unique(read_csv(hub / "r85/results/sol_4/output/gaps.csv"), lambda row: key(row, row["phase"]))
    queue = unique((row for row in read_csv(hub / "r86/queue.csv") if row["kind"] in PHASES), lambda row: key(row, row["kind"]))
    projection = unique((row for row in read_csv(hub / "r86/shared/recovery.csv") if row["kind"] in PHASES),
                        lambda row: key(row, row["kind"]))
    require(prior.keys() == price_keys and len(price_keys) == 18_941, "coverage.csv", "R85_PRICE_SET_MISMATCH")
    require(gaps.keys() == queue.keys() == projection.keys() == unknown_keys and len(unknown_keys) == 424,
            "queue.csv", "SOURCE_GAP_SET_MISMATCH")
    for row_key, row in projection.items():
        status = row["result"]
        admitted = cents(row["conditional_cents"], row_key)
        candidate = cents(row["candidate_cents"], row_key)
        require(status in ("UNKNOWN", "CASH_ONLY") and (status == "CASH_ONLY") == (admitted is not None),
                row_key, "INCONSISTENT_RECOVERY_DISPOSITION")
        if admitted is not None:
            require(row["kind"] == "CLOSE" and admitted == candidate, row_key, "CASH_ONLY_DIFFERS_FROM_CANDIDATE")
        require(row["focus"] == queue[row_key]["focus"] == prior[row_key]["price_possible"]
                and row["reason"] == queue[row_key]["reason"] == gaps[row_key]["reason"], row_key, "GAP_REASON_OR_FOCUS_MISMATCH")
    focus = {row_key for row_key, row in queue.items() if row["focus"] == "1"}
    overlap = unique(read_csv(hub / "r85/acceptance/output/overlap.csv"), lambda row: key(row, "CLOSE"))
    require(len(focus) == 20 and focus == overlap.keys(), "overlap.csv", "R85_PRIORITY_KEYS_MISMATCH")
    require(all(gaps[row_key]["group"] == overlap[row_key]["group"] for row_key in focus), "overlap.csv", "R85_PRIORITY_GROUP_MISMATCH")
    return projection, prior, focus


def calculation(root):
    verify_inputs(root)
    closes, marks, sessions = quote_calendar(root)
    recovered, coverage, focus = approved_projection(root, closes, marks)
    pairs, denominators, shared = paired_observations(closes, marks)
    gaps = gap_rows(recovered.values(), closes, marks)
    runs = close_runs(closes, sessions, focus)
    require(sum(row["sessions"] for row in runs) == sum(row["phase"] == "CLOSE" for row in gaps),
            "close_runs.csv", "CLOSE_GAPS_OUTSIDE_RUNS")
    queue = independent_queue(gaps, recovered, coverage)
    stats = describe(YEARS, sessions, pairs, denominators, shared, gaps, runs, queue)
    report = {"status": "OK", "market_admission": "NOT_GRANTED", "role": "sol_4", "base_sha": BASE_SHA,
              "manifest_sha256": MANIFEST_SHA, "evidence_scope": "SAME_S04_SUPPLIER", **stats}
    return report, {"pairs.csv": pairs, "gaps.csv": gaps, "close_runs.csv": runs, "independent_queue.csv": queue}


def run(root, output):
    output.mkdir(parents=True, exist_ok=False)
    try:
        report, tables = calculation(root)
    except StudyStop as error:
        report = {"status": "STOP", "role": "sol_4", "base_sha": BASE_SHA, "key": error.key, "reason": str(error)}
    else:
        for name, rows in tables.items():
            write_csv(output / name, rows)
        (output / "section.md").write_text(section(report), encoding="utf-8")
    (output / "summary.json").write_text(json.dumps(report, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2) + "\n",
                                         encoding="utf-8")
    return report["status"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if run(args.root, args.output) != "OK":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
