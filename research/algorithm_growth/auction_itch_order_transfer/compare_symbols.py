"""Compare exact-time and exact-price C/N candidates for common Nasdaq symbols."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
UNIVERSE = HERE.parent / "auction_itch_order_universe"
DATES = ("2019-12-30", "2020-01-30")
STATES = ("buy_only", "sell_only", "both", "neither", "indeterminate", "outside_window")
PRESENT = {"buy_only", "sell_only", "both"}
LOW_NS = (15 * 60 + 59) * 60 * 10**9
HIGH_NS = (16 * 60 + 1) * 60 * 10**9


def load_states(path, summary_path, date):
    results = json.loads(summary_path.read_bytes())
    if results["method"]["date"] != date or not all(results["checks"].values()):
        raise ValueError(f"{summary_path}: unexpected trading date or failed audit")
    raw = path.read_bytes()
    evidence = results["symbol_evidence"]
    if hashlib.sha256(raw).hexdigest() != evidence["sha256"]:
        raise ValueError(f"{path}: per-symbol evidence does not match the reviewed audit")
    states = {}
    for line in raw.splitlines():
        row = json.loads(line)
        symbol = row["symbol"]
        if symbol in states or row["q_qty"] <= 0 or row["q_price_1e4"] <= 0:
            raise ValueError(f"{path}: duplicate symbol or non-positive closing trade: {symbol}")
        if not LOW_NS <= row["q_time_ns"] < HIGH_NS:
            states[symbol] = "outside_window"
            continue
        cn = row["same_time_price"]["C_N"]
        if cn["unknown"]["count"] or row["same_time_price_invalid_balance_count"]:
            states[symbol] = "indeterminate"
        elif cn["buy"]["count"] and cn["sell"]["count"]:
            states[symbol] = "both"
        elif cn["buy"]["count"]:
            states[symbol] = "buy_only"
        elif cn["sell"]["count"]:
            states[symbol] = "sell_only"
        else:
            states[symbol] = "neither"

    counts = Counter(states.values())
    summary = results["summary"]
    expected = {state: summary.get("symbols_C_N_" + state, 0) for state in STATES}
    expected["outside_window"] = summary.get("q_outside_window", 0)
    if len(states) != evidence["rows"] or expected != {state: counts[state] for state in STATES}:
        raise ValueError(f"{path}: classification disagrees with the reviewed audit summary")
    return states, evidence["sha256"]


def compare(first, second, first_sha, second_sha):
    common = first.keys() & second.keys()
    transitions = Counter((first[symbol], second[symbol]) for symbol in common)
    comparable = PRESENT | {"neither"}
    return {
        "dates": list(DATES),
        "sources": [
            {"symbols": len(first), "symbol_evidence_sha256": first_sha},
            {"symbols": len(second), "symbol_evidence_sha256": second_sha},
        ],
        "cohort": "positive Closing Q on both dates, paired by exact Nasdaq symbol",
        "common_symbols": len(common),
        "symbols_only_on_first_date": len(first.keys() - second.keys()),
        "symbols_only_on_second_date": len(second.keys() - first.keys()),
        "transitions_first_to_second": {
            left: {right: transitions[left, right] for right in STATES} for left in STATES
        },
        "comparable_symbols": sum(transitions[left, right] for left in comparable for right in comparable),
        "candidates_on_both_dates": sum(transitions[left, right] for left in PRESENT for right in PRESENT),
        "candidate_only_on_first_date": sum(transitions[left, "neither"] for left in PRESENT),
        "candidate_only_on_second_date": sum(transitions["neither", right] for right in PRESENT),
        "no_candidate_on_either_date": transitions["neither", "neither"],
        "buy_only_to_sell_only": transitions["buy_only", "sell_only"],
        "sell_only_to_buy_only": transitions["sell_only", "buy_only"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("first_symbols", type=Path, help="2019-12-30 per-symbol JSONL")
    parser.add_argument("second_symbols", type=Path, help="2020-01-30 per-symbol JSONL")
    parser.add_argument("--check", action="store_true", help="compare against comparison.json")
    args = parser.parse_args()
    first, first_sha = load_states(args.first_symbols, UNIVERSE / "result.json", DATES[0])
    second, second_sha = load_states(args.second_symbols, HERE / "result.json", DATES[1])
    data = (json.dumps(compare(first, second, first_sha, second_sha), indent=2) + "\n").encode()
    if args.check:
        if (HERE / "comparison.json").read_bytes() != data:
            raise SystemExit("comparison.json differs from the frozen result")
        print("comparison.json: byte-for-byte match")
    else:
        print(data.decode(), end="")


if __name__ == "__main__":
    main()
