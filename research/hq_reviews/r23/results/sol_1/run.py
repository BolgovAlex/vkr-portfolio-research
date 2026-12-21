"""Исполнение подготовленных сценариев R23 вне Git"""

import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from market import ContractError, SYMBOLS, load_symbol
from summary import Observation, SUMMARY_FIELDS, TRANSITION_FIELDS, delay_transitions, monotonicity, summarize
from sweep import FILL_FIELDS, execute


LEVEL_FIELDS = ("case_id", "level", "price_1e4", "available_shares", "taken_shares", "remaining_shares", "action")
STOP_FIELDS = ("symbol", "key", "reason")


def outside_git(path):
    resolved = path.resolve()
    if any((parent / ".git").exists() for parent in (resolved, *resolved.parents)):
        raise ValueError(f"{path}: вход и выход должны быть вне Git")
    return resolved


def csv_output(path, fields, rows):
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def calculate_symbol(source, symbol):
    orders, snapshots = load_symbol(source, symbol)
    observations, levels = [], []
    for order in orders:
        signal = snapshots.get(order.signal_ns)
        arrival = snapshots.get(order.arrival_ns)
        fill, visited = execute(order, signal, arrival)
        observations.append(Observation(order, arrival, fill, sum(level.taken_shares > 0 for level in visited)))
        for step in visited:
            levels.append({
                "case_id": order.case_id, "level": step.level, "price_1e4": step.price_1e4,
                "available_shares": step.available_shares, "taken_shares": step.taken_shares,
                "remaining_shares": step.remaining_shares, "action": step.action,
            })
    return observations, levels, snapshots


def calculate(source):
    observations, levels, stops, coverage = [], [], [], {}
    for symbol in SYMBOLS:
        try:
            cases, detail, snapshots = calculate_symbol(source, symbol)
            audit = monotonicity(cases)
            if audit["violations"]:
                first = audit["violations"][0]
                raise ContractError((first["q1"], first["q2"]), "нарушена монотонность VWAP")
        except ContractError as err:
            issue = {"symbol": symbol, "key": str(err.key), "reason": err.reason}
            stops.append(issue)
            coverage[symbol] = {"status": "STOP", "issue": issue}
            continue
        observations.extend(cases)
        levels.extend(detail)
        coverage[symbol] = {
            "status": "PASS", "cases": len(cases), "snapshots": len(snapshots),
            "usable_snapshots": sum(s.status == "OK" for s in snapshots.values()),
            "monotonicity": audit,
        }
    return sorted(observations, key=lambda case: case.order.case_id), levels, stops, coverage


def report_outputs(output, observations, levels, stops, coverage):
    aggregated = summarize(observations)
    tables = (
        ("fills.csv", FILL_FIELDS, (case.fill for case in observations)),
        ("depth_summary.csv", SUMMARY_FIELDS, aggregated),
        ("delay_transitions.csv", TRANSITION_FIELDS, delay_transitions(observations)),
        ("stops.csv", STOP_FIELDS, stops),
    )
    for name, fields, rows in tables:
        csv_output(output / name, fields, rows)

    levels_file = output / "levels.csv"
    csv_output(levels_file, LEVEL_FIELDS, sorted(levels, key=lambda row: (row["case_id"], row["level"])))
    report = {
        "status": "STOP" if stops else "PASS",
        "cases": len(observations),
        "signals": len({(case.order.symbol, case.order.signal_ns) for case in observations}),
        "orders": len({case.order.order_id for case in observations}),
        "coverage": coverage,
        "totals": aggregated[0],
        "public_sha256": {name: sha256((output / name).read_bytes()).hexdigest() for name, _, _ in tables},
        "private": {"levels.csv": {"rows": len(levels), "sha256": sha256(levels_file.read_bytes()).hexdigest()}},
        "scope_unknown": {"R22": {"orders": 67, "reason": "нет синхронного L2 в R23"}},
        "optimizer_calls": 0, "trading_engine_calls": 0,
    }
    text = json.dumps(report, default=str, sort_keys=True, indent=2, ensure_ascii=False)
    (output / "report.json").write_text(text + "\n", encoding="utf-8")
    for stop in stops:
        print(f"STOP {stop['symbol']} {stop['key']}: {stop['reason']}", file=sys.stderr)
    print(f"{report['status']} Sol 1 {report['cases']} cases, {report['signals']} signals, {report['orders']} orders")
    return 1 if stops else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        source, output = outside_git(args.input), outside_git(args.output)
        output.mkdir(mode=0o700)
        return report_outputs(output, *calculate(source))
    except (OSError, ValueError) as err:
        print(f"STOP: {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
