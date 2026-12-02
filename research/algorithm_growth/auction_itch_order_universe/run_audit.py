#!/usr/bin/env python3
"""Rebuild visible order books for the frozen 2019 Nasdaq closing-Q cohort."""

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
ARCHIVE_SHA = "ef03df46a27e6bda4dead017f84c2e3979df7211f02c7868b51d53fceb99c689"
TABLE_SHA = "8c009e3fe42de801b44f19b075746952d0e5bfad59d008984bc9b4086d16ee4e"
COVERAGE = Path("research/algorithm_growth/auction_itch_cutoff_coverage")
LINKAGE = Path("research/algorithm_growth/auction_itch_order_linkage/result.json")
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


def load_reference(archive, repository):
    table = repository / COVERAGE / "selected.csv.gz"
    prior_result = repository / COVERAGE / "result.json"
    linkage_result = repository / LINKAGE
    require(
        archive.stat().st_size == 3524013057 and sha_file(archive) == ARCHIVE_SHA,
        "archive length or SHA-256 mismatch",
    )
    require(sha_file(table) == TABLE_SHA, "prior 2019 table SHA-256 mismatch")
    prior = json.loads(prior_result.read_text())
    require(
        prior["source"]["date"] == "2019-12-30"
        and prior["source"]["archive_sha256"] == ARCHIVE_SHA,
        "prior source differs",
    )
    require(
        prior["cohort"]["listed_production_unbroken_q"] == 3511
        and prior["cohort"]["positive_q"] == 2460,
        "prior cohort mismatch",
    )
    with gzip.open(table, "rt", newline="") as source:
        rows = list(csv.DictReader(source))
    require(len(rows) == 3511, "prior table row count mismatch")
    selected = [row for row in rows if row["q_status"] == "positive"]
    require(
        len(selected) == 2460 and len({row["locate"] for row in selected}) == 2460,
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
    old = json.loads(linkage_result.read_text())
    require(old["source"]["sha256"] == ARCHIVE_SHA, "three-symbol source differs")
    return selected, old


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


def execute(archive, selected, temporary):
    temp = Path(temporary)
    expected_file = temp / "expected.tsv"
    expected_file.write_text(
        "".join(" ".join(map(str, prior_q_tuple(row))) + "\n" for row in selected)
    )
    executable = temp / "audit"
    raw_file = temp / "raw.jsonl"
    subprocess.run(
        ["clang++", "-O3", "-std=c++17", "-Wall", "-Wextra",
         str(HERE / "audit.cpp"), "-lz", "-o", str(executable)],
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


def compare_three_symbols(symbols, old):
    wanted = {"AAPL", "AMD", "MSFT"}
    evidence = old["evidence"]
    for kind in ("closing_cross", "same_time_and_price"):
        if {row["symbol"] for row in evidence
            if row["kind"] == kind and row["symbol"] in wanted} != wanted:
            return False
    by_name = {row["symbol"]: row for row in symbols}
    if not wanted <= by_name.keys():
        return False
    for previous in evidence:
        name = previous.get("symbol")
        if name not in wanted:
            continue
        current = by_name[name]
        if previous["kind"] == "closing_cross":
            actual = (
                current["q_match"], current["q_time_ns"], current["q_qty"],
                current["q_price_1e4"], current["equal_q_match_E"],
                current["equal_q_match_C"],
            )
            expected = (
                previous["match"], previous["ts_ns"], previous["qty"],
                previous["price_1e4"], previous["equal_match_in_window_E"],
                previous["equal_match_in_window_C_printable_Y"]
                + previous["equal_match_in_window_C_printable_N"],
            )
            if actual != expected:
                return False
        if previous["kind"] == "same_time_and_price":
            for group in GROUPS:
                for side in SIDES:
                    old_sum = previous["groups"][group][side]
                    new_sum = current["same_time_price"][group][side]
                    old_values = (
                        old_sum["count"], old_sum["shares"],
                        old_sum["excluded_broken_count"], old_sum["excluded_broken_shares"],
                    )
                    if old_values != tuple(new_sum[key] for key in SUM_KEYS):
                        return False
    return True


def validate(returncode, run, symbols, selected, old):
    expected = {prior_q_tuple(row) for row in selected}
    actual = {observed_q_tuple(row) for row in symbols}
    return {
        "process_and_gzip_ok": returncode == 0 and run["errors"] == 0 and run["gzip_status"] == 0,
        "end_of_messages_final": (
            run["start_count"] == run["end_count"] == 1 and run["after_end"] == 0
            and run["last"] == "S" and run["last_code"] == "C"
        ),
        "full_day_matches_previous": (
            run["records"] == 268744780 and run["uncompressed_bytes"] == 8251407909
            and run["all_Q"] == 17836 and run["closing_Q"] == 8906 and run["all_B"] == 0
        ),
        "universe_counts_match_previous": (
            run["eligible_Q"] == 3511 and run["positive_Q"] == 2460 and run["zero_Q"] == 1051
        ),
        "universe_members_and_Q_values_match_previous": (
            len(symbols) == 2460 and actual == expected and run["q_mismatch"] == 0
            and run["selected_without_unique_Q"] == 0
        ),
        "directory_consistent": run["directory_conflict"] == 0 and run["missing_directory_Q"] == 0,
        "all_closing_Q_inside_window": all(LOW_NS <= row["q_time_ns"] < HIGH_NS for row in symbols),
        "prior_three_symbol_results_match": compare_three_symbols(symbols, old),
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
        for group in GROUPS:
            for side in SIDES:
                for key in SUM_KEYS:
                    summary["same_time_price"][group][side][key] += row["same_time_price"][group][side][key]
        buy = bool(row["same_time_price"]["C_N"]["buy"]["count"])
        sell = bool(row["same_time_price"]["C_N"]["sell"]["count"])
        category = "both" if buy and sell else "buy_only" if buy else "sell_only" if sell else "neither"
        summary["symbols_C_N_" + category] += 1
    return summary


def build_result(archive, run, symbols, checks, symbol_bytes):
    return {
        "source": {
            "archive": archive.name, "bytes": archive.stat().st_size, "sha256": ARCHIVE_SHA,
            "prior_table": str(COVERAGE / "selected.csv.gz"), "prior_table_sha256": TABLE_SHA,
            "prior_result": str(COVERAGE / "result.json"), "prior_linkage_result": str(LINKAGE),
        },
        "method": {
            "date": "2019-12-30",
            "cohort": "unbroken positive Closing Q for Nasdaq Q/G/S, authenticity P",
            "window_ET": "[15:59:00,16:01:00)",
            "same_time_price": (
                "exact Q timestamp and execution price, displayed order side, excluding execution "
                "match IDs with B anywhere in day; no claim of equal Q match or total cross volume"
            ),
            "unknown_E": "at exact Q timestamp unlinked E has unknown execution price and is counted separately",
            "E_printable": "E has no printable field", "price_units": "1/10000 USD",
            "audit_cpp_sha256": sha_file(HERE / "audit.cpp"),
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
    parser.add_argument("repository", type=Path, help="checkout with prior 2019 references")
    parser.add_argument("--check", action="store_true", help="compare output with result.json")
    parser.add_argument("--symbols-out", type=Path, help="optionally write per-symbol JSONL")
    args = parser.parse_args()
    started = time.monotonic()
    archive, repository = args.archive.resolve(), args.repository.resolve()
    selected, old = load_reference(archive, repository)
    with tempfile.TemporaryDirectory(prefix="nasdaq-universe-") as temporary:
        returncode, run, symbols, elapsed = execute(archive, selected, temporary)
    checks = validate(returncode, run, symbols, selected, old)
    symbol_bytes = "".join(
        json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n" for row in symbols
    ).encode("utf-8")
    result = build_result(archive, run, symbols, checks, symbol_bytes)
    data = (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    if args.symbols_out:
        require(args.symbols_out.resolve() != (HERE / "result.json").resolve(), "symbols output cannot overwrite result.json")
        args.symbols_out.write_bytes(symbol_bytes)
    if args.check:
        reference = HERE / "result.json"
        require(reference.read_bytes() == data, "byte comparison with result.json failed")
        print("result.json: byte-for-byte match", file=sys.stderr)
    else:
        sys.stdout.buffer.write(data)
    print(f"parse_seconds={elapsed:.3f}; total_seconds={time.monotonic() - started:.3f}", file=sys.stderr)
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print(f"audit failed: {error}", file=sys.stderr)
        raise SystemExit(1)
