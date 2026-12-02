"""Reproduce the closing-window order linkage audit for the pinned Nasdaq day."""

from argparse import ArgumentParser
from hashlib import file_digest
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory


HERE = Path(__file__).resolve().parent
EXPECTED_BYTES = 3524013057
EXPECTED_SHA256 = "ef03df46a27e6bda4dead017f84c2e3979df7211f02c7868b51d53fceb99c689"
PRIOR_Q = {
    "AAPL": {"ts_ns": 57600473145631, "qty": 1335177, "price_1e4": 2915200, "match": 7275128},
    "MSFT": {"ts_ns": 57600797339836, "qty": 2279904, "price_1e4": 1575900, "match": 7283846},
}
BALANCE_ERRORS = (
    "missing_order", "invalid_quantity", "duplicate_active_order_id",
    "invalid_printable", "symbol_locate_mismatch",
)


def sha256(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def decorate_times(item):
    if isinstance(item, dict):
        for key, value in list(item.items()):
            if key.endswith("ts_ns") and isinstance(value, int):
                seconds, nanoseconds = divmod(value, 10**9)
                hours, seconds = divmod(seconds, 3600)
                minutes, seconds = divmod(seconds, 60)
                item[f"{key}_ET"] = f"{hours:02}:{minutes:02}:{seconds:02}.{nanoseconds:09}"
            decorate_times(value)
    elif isinstance(item, list):
        for value in item:
            decorate_times(value)


def extract(source, cpp):
    with TemporaryDirectory(prefix="vkr-itch-order-linkage-") as directory:
        exe = Path(directory) / "audit"
        jsonl = Path(directory) / "evidence.jsonl"
        subprocess.run(["clang++", "-O3", "-std=c++17", str(cpp), "-lz", "-o", str(exe)], check=True)
        subprocess.run([str(exe), str(source), str(jsonl)], check=True)
        return [json.loads(line) for line in jsonl.read_text().splitlines()]


def verification(evidence):
    run, = (row for row in evidence if row["kind"] == "run")
    run.pop("elapsed_seconds")
    stats = [row for row in evidence if row["kind"] == "stats"]
    crosses = {row["symbol"]: row for row in evidence if row["kind"] == "closing_cross"}
    same_time = [row for row in evidence if row["kind"] == "same_time_and_price"]
    return {
        "gzip_read_and_close_without_error": run["errors"] == 0 and run["gzip_close_code"] == 0,
        "one_final_end_of_messages": (
            run["end_of_messages_count"] == 1 and run["records_after_end"] == 0
            and run["last_type"] == "S" and run["last_system_code"] == "C"
        ),
        "three_symbols_located": len(stats) == 3 and all(row["locate"] >= 0 for row in stats),
        "order_balance_and_linkage_clean": all(row[key] == 0 for row in stats for key in BALANCE_ERRORS),
        "matches_prior_full_day_record_and_byte_counts": (
            run["records"] == 268744780 and run["uncompressed_bytes"] == 8251407909
        ),
        "one_closing_cross_per_symbol_in_window": (
            sum(row["kind"] == "closing_cross" for row in evidence) == 3
            and set(crosses) == {"AAPL", "AMD", "MSFT"}
            and all(row["in_window"] for row in crosses.values())
        ),
        "same_time_price_classified": (
            len(same_time) == 3
            and all(group["unknown"]["count"] == group["unknown"]["excluded_broken_count"] == 0
                    for row in same_time for group in row["groups"].values())
            and all(row["groups"]["C_other"][side]["count"] == 0
                    for row in same_time for side in ("buy", "sell", "unknown"))
        ),
        "prior_q_fields_match": all(
            symbol in crosses
            and all(crosses[symbol][field] == value for field, value in expected.items())
            for symbol, expected in PRIOR_Q.items()
        ),
    }


def audit(source):
    if source.stat().st_size != EXPECTED_BYTES or sha256(source) != EXPECTED_SHA256:
        raise ValueError("Nasdaq gzip differs from the pinned 30 December 2019 input")
    cpp = HERE / "audit.cpp"
    evidence = extract(source, cpp)
    checks = verification(evidence)
    failed = [key for key, accepted in checks.items() if not accepted]
    if failed:
        raise ValueError(f"ITCH checks failed: {failed}")
    decorate_times(evidence)
    return {
        "source": {
            "file": "12302019.NASDAQ_ITCH50.gz",
            "bytes": EXPECTED_BYTES,
            "sha256": EXPECTED_SHA256,
            "download_url": "https://emi.nasdaq.com/ITCH/Nasdaq%20ITCH/12302019.NASDAQ_ITCH50.gz",
            "itch_5_spec": "https://www.nasdaqtrader.com/content/technicalsupport/specifications/dataproducts/NQTVITCHSpecification_5.0.pdf",
            "binaryfile_spec": "https://nasdaqtrader.com/content/technicalSupport/specifications/dataproducts/binaryfile.pdf",
        },
        "audit": {
            "source_cpp_sha256": sha256(cpp),
            "runner_sha256": sha256(Path(__file__)),
            "window_ET": "[15:59:00,16:01:00)",
            "sample_selection_ET": "[15:59:55,16:00:10), first two per symbol and E/C printable category",
            "example_events_scope": (
                "Add or replace descriptor, selected execution and later tracked events. "
                "Intervening events before selection may be absent from the example."
            ),
            "price_units": "1/10000 USD",
            "match_scope": "All E/C messages for each selected symbol in the window",
            "same_time_price_scope": (
                "E/C linked to displayed orders at the exact Q time and execution price, separately per order "
                "side, excluding execution match IDs with B anywhere in the day"
            ),
            "dash_printable": "E has no printable field",
            "offset_units": "byte offset of the two-byte frame prefix in the uncompressed stream",
        },
        "previous_run_comparison": {
            "path": "research/algorithm_growth/auction_itch_imbalance/verification.json",
            "scope": "Same trading day and same gzip bytes; Q time, qty, price and match",
            "q": PRIOR_Q,
        },
        "checks": checks,
        "evidence": evidence,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    output = json.dumps(audit(args.archive), indent=2, ensure_ascii=False) + "\n"
    if args.check:
        if (HERE / "result.json").read_bytes() != output.encode():
            raise SystemExit("Stored Nasdaq order linkage audit differs")
        print("Exact Nasdaq order linkage replay passed")
    else:
        print(output, end="")


if __name__ == "__main__":
    main()
