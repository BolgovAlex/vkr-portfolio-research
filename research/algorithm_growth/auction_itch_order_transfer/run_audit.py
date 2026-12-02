#!/usr/bin/env python3
"""Rebuild visible order books for the frozen 2020 Nasdaq closing-Q cohort."""

import argparse
import csv
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
ARCHIVE_SHA = "8f5399155242f8d84338c36fdd78a47c0b0aa3df5707829b20c5158c258364c6"
TABLE_SHA = "4d6521448734d6e0bda200937accf94c1b96726bb4f023b01e74edd0f2a3d45c"
COVERAGE = Path("research/algorithm_growth/auction_itch_cutoff_transfer")
ENGINE_SHA = "dd4258dfd80a4aaf511431efc942121d7c1160e8f0ff59a5d1800c0d6f4fcafc"
GROUPS = ("E", "C_Y", "C_N", "C_other")
SIDES = ("buy", "sell", "unknown")
SUM_KEYS = ("count", "shares", "excluded_B_count", "excluded_B_shares")
TYPES = "AFUECXD"
LOW_NS = (15 * 3600 + 59 * 60) * 10**9
HIGH_NS = (16 * 3600 + 60) * 10**9


def sha_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(8 * 1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def load_reference(archive, repository, engine):
    table = repository / COVERAGE / "selected.csv.gz"
    prior_result = repository / COVERAGE / "result.json"
    receipt_path = repository / COVERAGE / "input-receipt.json"
    require(
        archive.stat().st_size == 5597158940 and sha_file(archive) == ARCHIVE_SHA,
        "archive length or SHA-256 mismatch",
    )
    require(sha_file(table) == TABLE_SHA, "prior 2020 table SHA-256 mismatch")
    receipt = json.loads(receipt_path.read_text())
    require(
        (receipt["date"], receipt["bytes"], receipt["sha256"])
        == ("2020-01-30", 5597158940, ARCHIVE_SHA),
        "prior receipt differs",
    )
    prior = json.loads(prior_result.read_text())
    require(
        prior["source"]["date"] == "2020-01-30"
        and prior["source"]["archive_sha256"] == ARCHIVE_SHA,
        "prior source differs",
    )
    require(
        prior["cohort"]["listed_production_unbroken_q"] == 3549
        and prior["cohort"]["positive_q"] == 2722,
        "prior cohort mismatch",
    )
    with gzip.open(table, "rt", newline="") as source:
        rows = list(csv.DictReader(source))
    require(len(rows) == 3549, "prior table row count mismatch")
    selected = [row for row in rows if row["q_status"] == "positive"]
    require(
        len(selected) == 2722 and len({row["locate"] for row in selected}) == 2722,
        "prior positive-Q cohort is not unique",
    )
    require(
        all(
            row["market_category"] in ("Q", "G", "S")
            and row["authenticity"] == "P"
            and row["q_broken"] == "0"
            and int(row["q_shares"]) > 0
            and int(row["q_price_raw_1e4"]) > 0
            for row in selected
        ),
        "invalid prior positive-Q record",
    )
    selected.sort(key=lambda row: int(row["locate"]))
    require(sha_file(engine) == ENGINE_SHA, "C++ engine differs from frozen 2019 audit")
    return selected, prior


def prior_q_tuple(row):
    return (
        int(row["locate"]), row["symbol"], int(row["q_time_ns"]),
        int(row["q_shares"]), int(row["q_price_raw_1e4"]), int(row["q_match_id"]),
    )


def observed_q_tuple(row):
    return (
        row["locate"], row["symbol"], row["q_time_ns"],
        row["q_qty"], row["q_price_1e4"], row["q_match"],
    )


def execute(archive, selected, engine, temporary):
    temp = Path(temporary)
    expected_file = temp / "expected.tsv"
    expected_file.write_text(
        "".join(" ".join(map(str, prior_q_tuple(row))) + "\n" for row in selected)
    )
    executable = temp / "audit"
    raw_file = temp / "raw.jsonl"
    subprocess.run(
        ["clang++", "-O3", "-std=c++17", "-Wall", "-Wextra",
         str(engine), "-lz", "-o", str(executable)],
        check=True,
    )
    process = subprocess.run(
        [str(executable), str(archive), str(expected_file), str(raw_file)],
        check=False,
    )
    with raw_file.open() as raw:
        run = json.loads(next(raw))
        symbols = [json.loads(line) for line in raw]
    elapsed = run.pop("elapsed_seconds")
    symbols.sort(key=lambda row: row["locate"])
    return process.returncode, run, symbols, elapsed


def validate(returncode, run, symbols, selected, prior):
    expected = {prior_q_tuple(row) for row in selected}
    actual = {observed_q_tuple(row) for row in symbols}
    return {
        "process_and_gzip_ok": returncode == 0 and run["errors"] == 0 and run["gzip_status"] == 0,
        "end_of_messages_final": (
            run["start_count"] == run["end_count"] == 1 and run["after_end"] == 0
            and run["last"] == "S" and run["last_code"] == "C"
        ),
        "full_day_matches_previous": (
            run["records"] == prior["checks"]["records"]
            and run["uncompressed_bytes"] == prior["checks"]["uncompressed_bytes"]
            and run["all_Q"] == prior["checks"]["Q_all"]
            and run["closing_Q"] == prior["checks"]["Q_closing_C"]
            and run["all_B"] == prior["checks"]["B_all"]
            and run["broken_Q"] == prior["checks"]["broken_q"]
        ),
        "universe_counts_match_previous": (
            run["eligible_Q"] == 3549 and run["positive_Q"] == 2722 and run["zero_Q"] == 827
        ),
        "universe_members_and_Q_values_match_previous": (
            len(symbols) == 2722 and actual == expected and run["q_mismatch"] == 0
            and run["selected_without_unique_Q"] == 0
        ),
        "directory_consistent": run["directory_conflict"] == 0 and run["missing_directory_Q"] == 0,
    }


def summarize(symbols):
    summary = {
        "symbols": len(symbols), "match_q_E": 0, "match_q_C": 0,
        "match_q_excluded_B": 0, "symbols_match_q_E": 0, "symbols_match_q_C": 0,
        "same_time_unknown_price_E_count": 0, "same_time_unknown_price_E_shares": 0,
        "same_time_unknown_price_E_excluded_B": 0,
        "same_time_price_invalid_balance_count": 0,
        "same_time_price_invalid_balance_shares": 0, "same_time_invalid_printable": 0,
        "symbols_C_N_buy_only": 0, "symbols_C_N_sell_only": 0,
        "symbols_C_N_both": 0, "symbols_C_N_neither": 0,
        "symbols_C_N_indeterminate": 0,
        "q_inside_window": 0, "q_outside_window": 0,
        "same_time_price": {
            group: {side: {key: 0 for key in SUM_KEYS} for side in SIDES}
            for group in GROUPS
        },
        "unlinked_by_type": {}, "unlinked_window_by_type": {},
        "overdraw_by_type": {}, "duplicate_active_id_by_type": {},
        "symbols_with_unlinked": 0, "symbols_with_unlinked_window": 0,
        "symbols_with_overdraw": 0, "invalid_side": 0, "symbol_mismatch": 0,
    }
    count_maps = (
        ("missing_order", "unlinked_by_type"),
        ("missing_order_window", "unlinked_window_by_type"),
        ("overdraw", "overdraw_by_type"),
        ("duplicate_active_id", "duplicate_active_id_by_type"),
    )
    for _, target in count_maps:
        summary[target] = {message_type: 0 for message_type in TYPES}
    for row in symbols:
        for message_type in ("E", "C"):
            count = row["equal_q_match_" + message_type]
            summary["match_q_" + message_type] += count
            summary["symbols_match_q_" + message_type] += bool(count)
        summary["match_q_excluded_B"] += row["equal_q_match_excluded_B"]
        for key in (
            "same_time_unknown_price_E_count", "same_time_unknown_price_E_shares",
            "same_time_unknown_price_E_excluded_B", "same_time_price_invalid_balance_count",
            "same_time_price_invalid_balance_shares", "same_time_invalid_printable",
            "invalid_side", "symbol_mismatch",
        ):
            summary[key] += row[key]
        for source, target in count_maps:
            for message_type, count in row[source].items():
                summary[target][message_type] += count
        summary["symbols_with_unlinked"] += any(row["missing_order"].values())
        summary["symbols_with_unlinked_window"] += any(row["missing_order_window"].values())
        summary["symbols_with_overdraw"] += any(row["overdraw"].values())
        if not row["q_in_window"]:
            summary["q_outside_window"] += 1
            continue
        summary["q_inside_window"] += 1
        for group in GROUPS:
            for side in SIDES:
                for key in SUM_KEYS:
                    summary["same_time_price"][group][side][key] += row["same_time_price"][group][side][key]
        if (row["same_time_price"]["C_N"]["unknown"]["count"]
                or row["same_time_price_invalid_balance_count"]):
            summary["symbols_C_N_indeterminate"] += 1
            continue
        buy = bool(row["same_time_price"]["C_N"]["buy"]["count"])
        sell = bool(row["same_time_price"]["C_N"]["sell"]["count"])
        category = "both" if buy and sell else "buy_only" if buy else "sell_only" if sell else "neither"
        summary["symbols_C_N_" + category] += 1
    return summary


def build_result(archive, engine, run, symbols, checks, symbol_bytes):
    return {
        "source": {
            "archive": archive.name, "bytes": archive.stat().st_size, "sha256": ARCHIVE_SHA,
            "prior_table": str(COVERAGE / "selected.csv.gz"), "prior_table_sha256": TABLE_SHA,
            "prior_result": str(COVERAGE / "result.json"),
            "prior_receipt": str(COVERAGE / "input-receipt.json"),
        },
        "method": {
            "date": "2020-01-30",
            "cohort": "unbroken positive Closing Q for Nasdaq Q/G/S, authenticity P",
            "window_ET": "[15:59:00,16:01:00)",
            "same_time_price": (
                "exact Q timestamp and execution price, displayed order side, excluding execution "
                "match IDs with B anywhere in day; no claim of equal Q match or total cross volume"
            ),
            "unknown_E": "at exact Q timestamp unlinked E has unknown execution price and is counted separately",
            "E_printable": "E has no printable field", "price_units": "1/10000 USD",
            "audit_cpp_sha256": sha_file(engine),
            "outside_window": "Q outside the window is reported separately; same_time_price is null, not zero",
            "runner_sha256": sha_file(Path(__file__)),
        },
        "checks": checks, "run": run, "summary": summarize(symbols),
        "symbol_evidence": {
            "file": "symbols.jsonl", "sha256": hashlib.sha256(symbol_bytes).hexdigest(),
            "rows": len(symbols),
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("repository", type=Path, help="checkout with prior 2020 references")
    parser.add_argument("--engine", type=Path, required=True, help="unchanged 2019 universe audit.cpp")
    parser.add_argument("--check", action="store_true", help="compare output with result.json")
    parser.add_argument("--symbols-out", type=Path, help="optionally write per-symbol JSONL")
    args = parser.parse_args()
    started = time.monotonic()
    archive, repository, engine = args.archive.resolve(), args.repository.resolve(), args.engine.resolve()
    selected, prior = load_reference(archive, repository, engine)
    with tempfile.TemporaryDirectory(prefix="nasdaq-universe-") as temporary:
        returncode, run, symbols, elapsed = execute(archive, selected, engine, temporary)
    checks = validate(returncode, run, symbols, selected, prior)
    failed = [name for name, passed in checks.items() if not passed]
    require(not failed, "failed checks: " + ", ".join(failed))
    for row in symbols:
        row["q_in_window"] = LOW_NS <= row["q_time_ns"] < HIGH_NS
        if not row["q_in_window"]:
            row["same_time_price"] = None
    symbol_bytes = "".join(
        json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n" for row in symbols
    ).encode("utf-8")
    result = build_result(archive, engine, run, symbols, checks, symbol_bytes)
    data = (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    if args.check:
        reference = HERE / "result.json"
        require(reference.read_bytes() == data, "byte comparison with result.json failed")
        print("result.json: byte-for-byte match", file=sys.stderr)
    if args.symbols_out:
        protected = {
            (HERE / "result.json").resolve(), Path(__file__).resolve(), archive, engine,
            (repository / COVERAGE / "selected.csv.gz").resolve(),
            (repository / COVERAGE / "result.json").resolve(),
            (repository / COVERAGE / "input-receipt.json").resolve(),
        }
        require(args.symbols_out.resolve() not in protected, "symbols output would overwrite an input")
        args.symbols_out.write_bytes(symbol_bytes)
    if not args.check:
        sys.stdout.buffer.write(data)
    print(f"parse_seconds={elapsed:.3f}; total_seconds={time.monotonic() - started:.3f}", file=sys.stderr)
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print(f"audit failed: {error}", file=sys.stderr)
        raise SystemExit(1)
