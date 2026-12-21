"""Подготовить модуль сигнальных цен и выходов для годовых входов R25"""

import argparse
from collections import defaultdict
import csv
from hashlib import file_digest, sha256
import json
from pathlib import Path
import platform
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from archive import EARLY, MODELS, PILOT, PILOT_KEY, check_hold, check_pilot, check_r21, decision_path, pilot_path, r21_path
from marks import (
    EXIT_COLUMNS, FORECAST, HQ, ISSUE_COLUMNS, MARK_COLUMNS, MARK_SOURCE, RANK, Failure,
    check_order, index, issue, load_grid, mark_rows, parquet_rows, read_csv, require, track_membership,
)


MANIFEST_SHA = "f24da66cbd020af9e4f417de32bda20201f8d5c5ad141068cf33ed3301078520"
PREFIX_HOLDINGS = PILOT / "prefix/holdings.csv"
PREFIX_STATE = PILOT / "prefix/state.csv"
READ_ERRORS = (ValueError, KeyError, TypeError, ArithmeticError, OSError, csv.Error, ImportError)


def failure(err):
    return err if isinstance(err, Failure) else Failure(str(err), "UNKNOWN" if isinstance(err, FileNotFoundError) else "STOP")


def checked(action, issues, path, signal="", model=""):
    try:
        return action()
    except READ_ERRORS as err:
        issues.append(issue(path, failure(err), signal, model=model))
        return None


def read_manifest():
    raw = (HERE / "manifest.json").read_bytes()
    require(sha256(raw).hexdigest() == MANIFEST_SHA, "изменен замороженный манифест")
    return json.loads(raw)


def verify_inputs(root, manifest, issues):
    availability = {}
    for path, digest in manifest["sha256"].items():
        try:
            with (root / path).open("rb") as file:
                require(file_digest(file, "sha256").hexdigest() == digest, "SHA-256 отличается от закрепленного")
            availability[path] = "PASS"
        except READ_ERRORS as err:
            problem = failure(err)
            availability[path] = problem.status
            issues.append(issue(path, problem))
    return availability


def tape_ids(path):
    signals = json.loads(path.read_bytes())["signals"]
    require(isinstance(signals, dict), "неверный формат списков выпуска")
    return signals


def annual_marks(root, grid_files, availability, issues):
    marks, exits = [], []
    if any(availability[path] != "PASS" for path in grid_files):
        return marks, exits

    tapes = {}
    for path in (FORECAST, RANK):
        if availability[path] == "PASS":
            tapes[path] = checked(lambda: tape_ids(root / path), issues, path)

    try:
        for window, keys in track_membership(load_grid(root)):
            order_issues = []
            order_statuses = []
            for path in (FORECAST, RANK):
                if tapes.get(path) is None:
                    order_statuses.append(availability[path] if availability[path] != "PASS" else "STOP")
                    continue
                checked(lambda: check_order(window, keys, tapes[path]), order_issues, path, window.signal)
            order_statuses.extend(row["status"] for row in order_issues)
            issues.extend(order_issues)
            source_status = availability[MARK_SOURCE]
            source = []
            if source_status == "PASS":
                source = checked(lambda: parquet_rows(root, window), issues, MARK_SOURCE, window.signal)
                if source is None:
                    source, source_status = [], issues[-1]["status"]
            dated_marks, dated_exits, dated_issues = mark_rows(
                window, keys, source, status(order_statuses), source_status,
            )
            marks.extend(dated_marks)
            exits.extend(dated_exits)
            issues.extend(dated_issues)
    except READ_ERRORS as err:
        issues.append(issue(HQ / "inputs", failure(err)))
    return marks, exits


def available(availability, path):
    return availability.get(str(path)) == "PASS"


def archives(root, availability, marks, issues):
    by_date = defaultdict(dict)
    for row in marks:
        by_date[row["signal"]][row["security_id"]] = row
    r21, pilot, holds = {}, {}, []
    for signal in EARLY:
        path = r21_path(signal)
        if available(availability, path) and signal in by_date:
            result = checked(lambda: check_r21(root, signal, by_date[signal]), issues, path, signal)
            if result is not None:
                r21[signal], differences = result
                issues.extend(differences)
    prior = None
    if available(availability, PREFIX_HOLDINGS):
        prior = checked(lambda: index(read_csv(root / PREFIX_HOLDINGS), *PILOT_KEY), issues, PREFIX_HOLDINGS)
    saved_m = None
    for model in MODELS:
        path = pilot_path(model)
        if not available(availability, path):
            continue
        book = checked(lambda: index(read_csv(root / path), *PILOT_KEY), issues, path, model=model)
        if model == "M":
            saved_m = book
        if book is not None and prior is not None and by_date:
            result = checked(lambda: check_pilot(book, model, prior, by_date), issues, path, model=model)
            if result is not None:
                pilot[model], differences = result
                issues.extend(differences)
    if saved_m is not None and available(availability, PREFIX_STATE):
        states = checked(lambda: index(read_csv(root / PREFIX_STATE), "model", "signal"), issues, PREFIX_STATE)
        if states is not None:
            for signal in EARLY:
                folder = decision_path(signal)
                if all(available(availability, folder / name) for name in ("targets.csv", "certificates.json")):
                    keys = by_date.get(signal)
                    active = {sid for sid, row in keys.items() if row["active"] == "1"} if keys else None
                    result = checked(lambda: check_hold(root, signal, saved_m, states, active),
                                     issues, folder, signal, "M")
                    if result is not None:
                        matched, differences = result
                        holds.extend(matched)
                        issues.extend(differences)
    return dict(r21=r21, pilot=pilot, holds=holds)


def status(statuses):
    distinct = set(statuses)
    return "STOP" if "STOP" in distinct else ("UNKNOWN" if "UNKNOWN" in distinct else "PASS")


def summarize(marks, exits, controls, issues, availability):
    signals = {}
    for row in marks:
        own = signals.setdefault(row["signal"], dict(keys=0, conditional=0, active=0, exits=0, reentered=0))
        own["keys"] += 1
        own["active"] += row["active"] == "1"
        own["conditional"] += row["admission"] == "CONDITIONAL"
        own["exits"] += row["active"] == "0"
        own["reentered"] += row["reentered"]
    return {
        "status": status(row["status"] for row in issues),
        "python": platform.python_version(),
        "marks": len(marks),
        "conditional_marks": sum(row["admission"] == "CONDITIONAL" for row in marks),
        "strict_marks": sum(row["strict_status"] == "PASS" for row in marks),
        "strict_availability": "UNKNOWN",
        "exits": len(exits),
        "exit_transitions": sum(row["exit_from_prior_active"] for row in exits),
        "reentries": sum(row["reentered"] for row in marks),
        "distinct_security_ids": len({row["security_id"] for row in marks}),
        "signals": signals,
        "input_sha256_matches": sum(value == "PASS" for value in availability.values()),
        "archive": controls,
        "issues": dict(STOP=sum(row["status"] == "STOP" for row in issues),
                       UNKNOWN=sum(row["status"] == "UNKNOWN" for row in issues)),
        "optimizer_runs": 0, "new_orders": 0, "risk_runs": 0,
    }


def calculate(root):
    issues = []
    manifest = checked(read_manifest, issues, "manifest.json")
    marks, exits, availability = [], [], {}
    controls = dict(r21={}, pilot={}, holds=[])
    if manifest is not None:
        availability = verify_inputs(root, manifest, issues)
        marks, exits = annual_marks(root, manifest["groups"]["grid"], availability, issues)
        controls = archives(root, availability, marks, issues)
        if not issues:
            counts = (len(marks), len(exits), sum(controls["r21"].values()), sum(controls["pilot"].values()))
            if counts != (490, 298, 38, 106):
                issues.append(issue("coverage", Failure(f"неполная выдача {counts}")))
    report = summarize(marks, exits, controls, issues, availability)
    report["pyarrow"] = None
    sys_arrow = sys.modules.get("pyarrow")
    if sys_arrow is not None:
        report["pyarrow"] = sys_arrow.__version__
    return marks, exits, issues, report


def write_result(out, marks, exits, issues, report):
    for name, fields, rows in (
        ("marks.csv", MARK_COLUMNS, marks), ("exits.csv", EXIT_COLUMNS, exits),
        ("issues.csv", ISSUE_COLUMNS, issues),
    ):
        with (out / name).open("x", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    report["output_sha256"] = {
        name: sha256((out / name).read_bytes()).hexdigest() for name in ("marks.csv", "exits.csv", "issues.csv")
    }
    (out / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{report['status']} Sol 1: {len(marks)} marks, {len(exits)} exits, {len(issues)} issues")
    return int(report["status"] != "PASS")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    try:
        args.out.mkdir()
        return write_result(args.out, *calculate(args.root))
    except OSError as err:
        print(f"STOP: {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
