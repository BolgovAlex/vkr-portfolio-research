"""Статическая сверка цен двух путей и доказательства по обязательным выходам"""

import argparse
from collections import defaultdict
import csv
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from adapter import InputIssue, process, require
from parity import ParityError, parity_tables
from reachability import reachability_tables

BASE = "1d7e8fca4d1c0ed89f12509e296e943ff67c216e"
R25 = "research/hq_reviews/r25"
R58 = "research/hq_reviews/r58"
R59 = "research/hq_reviews/r59"
KIT = f"{R59}/kit.sha256"
KIT_SHA = "c8cc6a6221f42f938a44846f5f8c404b6372ae31af18eed5d28e8332f999f9e2"
COMMON = f"{R58}/common.py"
MANIFEST = f"{R58}/inputs/manifest.csv"
LIMITS = f"{R58}/results/sol_4/output/limits.csv"
GAPS = f"{R58}/results/sol_4/output/gaps.csv"
SCHEDULE = f"{R59}/kit/schedule.json"
R25_SOURCES = {
    "universe": (f"{R25}/inputs/universe.csv", ("signal",)),
    "marks": (f"{R25}/results/sol_1/output/marks.csv", ("signal",)),
    "closes": (f"{R25}/results/terra_a/closes.csv", ("signal", "date")),
    "execution": (f"{R25}/results/terra_a/execution.csv", ("signal", "date")),
    "settlement": (f"{R25}/results/terra_b/final/settlements.csv", ("sale_date",)),
}
R25_CALENDAR = (f"{R25}/inputs/windows.csv", f"{R25}/inputs/sessions.csv")


def verify(repo, path, digest):
    try:
        payload = (repo / path).read_bytes()
    except OSError as error:
        raise InputIssue("UNKNOWN", path, "PINNED_FILE_MISSING") from error
    require(sha256(payload).hexdigest() == digest, path, "PINNED_HASH_MISMATCH")
    return payload


def pinned_inputs(repo):
    kit = verify(repo, KIT, KIT_SHA).decode("utf-8").splitlines()
    declared = {path: digest for digest, path in (line.split(maxsplit=1) for line in kit)}
    versions = {KIT: KIT_SHA}
    payload = {}
    for path in (COMMON, MANIFEST, LIMITS, GAPS, SCHEDULE):
        require(path in declared, path, "MISSING_KIT_PIN")
        versions[path] = declared[path]
        payload[path] = verify(repo, path, declared[path])
    manifest = {
        row["path"]: row["sha256"]
        for row in csv.DictReader(payload[MANIFEST].decode("utf-8").splitlines())
    }
    for path in [p for p, _ in R25_SOURCES.values()] + list(R25_CALENDAR):
        require(path in manifest, path, "MISSING_R25_PIN")
        versions[path] = manifest[path]
        verify(repo, path, manifest[path])
    return payload, versions


def load_calendar(repo):
    spec = importlib.util.spec_from_file_location("r59_hq_calendar", repo / COMMON)
    if spec is None or spec.loader is None:
        raise InputIssue("STOP", COMMON, "IMPORT_UNAVAILABLE")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.calendar()


def check_schedule(slots, grid):
    require(isinstance(slots, list), SCHEDULE, "INVALID_SCHEDULE")
    expected = [
        (path, model, signal, days)
        for path in ("nominal", "zero")
        for signal, (days, _) in grid.items()
        for model in ("H", "B", "M")
    ]
    require(len(slots) == len(expected) == 72, SCHEDULE, "SLOT_COUNT_CONFLICT")
    by_path = []
    for path in ("nominal", "zero"):
        by_path.extend(slot for slot in slots if slot["path"] == path)
    for slot, (path, model, signal, days) in zip(by_path, expected, strict=True):
        require(slot["path"] == path and slot["model"] == model and slot["signal"] == signal
                and slot["days"] == days and slot["authorization"] == "NOT_GRANTED",
                f"{SCHEDULE}/{slot['slot']}", "SLOT_CONTENT_OR_ADMISSION_CONFLICT")
    require(len({slot["slot"] for slot in slots}) == 72, SCHEDULE, "DUPLICATE_SLOT")


def load_sources(repo, grid):
    sources = {}
    for source, (path, fields) in R25_SOURCES.items():
        by_key = defaultdict(list)
        with (repo / path).open(newline="", encoding="utf-8") as file:
            for row in csv.DictReader(file):
                key = row[fields[0]] if len(fields) == 1 else tuple(row[field] for field in fields)
                by_key[key].append(row)
        sources[source] = dict(by_key)

    expected_dates = {(signal, day) for signal, (days, _) in grid.items() for day in days}
    expected_first = {(signal, days[0]) for signal, (days, _) in grid.items()}
    for source, keys in (
        ("universe", set(grid)), ("marks", set(grid)), ("closes", expected_dates),
        ("execution", expected_first), ("settlement", {day for _, day in expected_dates}),
    ):
        unexpected = sorted(sources[source].keys() - keys)
        missing = sorted(keys - sources[source].keys())
        if unexpected:
            raise InputIssue("STOP", source, f"SLICE_OUTSIDE_CALENDAR {unexpected[0]}")
        if missing:
            raise InputIssue("UNKNOWN", source, f"MISSING_CALENDAR_SLICE {missing[0]}")
    return sources


def example(sources):
    signal, last = "2020-11-30", "2020-12-30"
    ids = {"CUSIP.58933Y105", "CUSIP.717081103"}
    universe = [r for r in sources["universe"][signal] if r["security_id"] in ids]
    marks = [r for r in sources["marks"][signal] if r["security_id"] in ids]
    closes = [r for r in sources["closes"][signal, last] if r["security_id"] in ids]
    base = {"path": "zero", "signal": signal, "universe": universe}
    requests = {
        "marks": {**base, "op": "marks", "date": signal, "marks": marks},
        "prices": {**base, "op": "prices", "date": last, "closes": closes, "execution": [],
                   "settlement": sources["settlement"][last]},
    }
    result: dict[str, object] = {"scope": "STATIC_EXAMPLE"}
    for op, request in requests.items():
        response = process(request)
        if response["status"] != "OK":
            issue = response["issues"][0]
            raise InputIssue(response["status"], issue["key"], issue["reason"])
        result[op] = {"request": request, "response": response}
    return result


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run(repo, output):
    output.mkdir(parents=True, exist_ok=True)
    status = {
        "base_sha": BASE, "year_start": "2019-12-31", "year_end": "2020-12-30",
        "model": "PLAN_CLOSE", "year_slots": "NOT_GRANTED", "annual_result": "UNKNOWN",
        "strict_2020_03_02": "STOP", "real_execution": "UNKNOWN", "observed_slippage": "UNKNOWN",
        "new_decisions": 0, "new_trading_paths": 0,
    }
    try:
        payload, versions = pinned_inputs(repo)
        grid = load_calendar(repo)
        check_schedule(json.loads(payload[SCHEDULE]), grid)
        sources = load_sources(repo, grid)
        parity = parity_tables(grid, sources, process)
        limits = list(csv.DictReader(payload[LIMITS].decode("utf-8").splitlines()))
        gaps = list(csv.DictReader(payload[GAPS].decode("utf-8").splitlines()))
        settlements = {day: rows[0] for day, rows in sources["settlement"].items()}
        reachability = reachability_tables(limits, gaps, settlements)
        examples = example(sources)
    except (InputIssue, ParityError) as error:
        write_json(output / "status.json", {
            **status, "analysis": error.status, "issues": [{"key": error.key, "reason": error.reason}],
        })
        return 2
    except (OSError, KeyError, ValueError) as error:
        reason = error.strerror if isinstance(error, OSError) else str(error)
        write_json(output / "status.json", {
            **status, "analysis": "STOP", "issues": [{"key": "static_inputs", "reason": reason}],
        })
        return 2

    for name, rows in {**parity, **reachability}.items():
        write_csv(output / name, rows)
    manifest_rows = [{"path": path, "sha256": digest} for path, digest in sorted(versions.items())]
    write_csv(output / "input_versions.csv", manifest_rows)
    write_json(output / "example.json", examples)
    write_json(output / "status.json", {
        **status, "analysis": "OK",
        "windows": len(grid), "sessions": sum(len(days) for days, _ in grid.values()),
        "prepared_paths": ["nominal", "zero"], "price_comparison": "PASS",
        "execution_inputs": len(limits), "daily_price_keys": sum(len(rows) for rows in sources["closes"].values()),
        "window_summary": reachability["stress_summary.csv"][0],
        "conditional_source_queue": reachability["source_queue.csv"],
    })
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    return run(args.repo, args.out)


if __name__ == "__main__":
    raise SystemExit(main())
