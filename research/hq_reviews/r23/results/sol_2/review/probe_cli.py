"""Искусственные подмены входов R23 с запуском программы из командной строки."""
import argparse
import csv
from fractions import Fraction
from itertools import product
import json
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import independent as oracle

MODULE = Path("research/hq_reviews/r23/results/sol_2")
SIGNAL = 36000 * 10**9
ARRIVAL = SIGNAL + 100 * 10**6
SYMBOL = "AMZN"


def write_fixture(root, mutation):
    for symbol in oracle.SYMBOLS:
        if symbol == SYMBOL and mutation == "missing_symbol":
            continue
        case = root / symbol
        case.mkdir(parents=True)
        by_bound = {}
        for i, (signal, delay) in enumerate(product(oracle.SIGNALS, oracle.DELAYS), 1):
            bound = signal * 10**9 + delay * 10**6
            s = dict(symbol=symbol, bound_ns=bound, row=i, time_ps=bound*1000-1, age_ps=1,
                     status="OK", reason="", asks=[[1000100,100],[1000300,150]], bids=[[999900,100],[999700,150]])
            if symbol == SYMBOL and bound == ARRIVAL:
                if mutation == "late_clock":
                    s.update(time_ps=bound*1000, age_ps=0)
                if mutation == "halted_arrival":
                    s.update(status="UNKNOWN", reason="HALTED", asks=[], bids=[])
            if symbol == SYMBOL and bound == SIGNAL and mutation == "halted_signal":
                s.update(status="UNKNOWN", reason="HALTED", asks=[], bids=[])
            by_bound[bound] = s
        with (case / "snapshots.jsonl").open("w") as stream:
            for s in by_bound.values():
                stream.write(json.dumps(s)+"\n")
        rows = []
        for second, side, quantity, offset, delay in product(oracle.SIGNALS, ("BUY","SELL"), oracle.QUANTITIES, oracle.OFFSETS, oracle.DELAYS):
            begin, end = second*10**9, second*10**9 + delay*10**6
            oid = f"{symbol}-{second}-{side}-{quantity}-{offset}"
            price = oracle.order_limit(by_bound[begin], side, offset)
            if mutation == "limit_follows_arrival" and symbol == SYMBOL and end == ARRIVAL and side == "BUY" and quantity == 100 and offset == 0:
                price += 100
            rows.append(dict(case_id=f"{oid}-{delay}",order_id=oid,symbol=symbol,signal_ns=begin,arrival_ns=end,delay_ms=delay,
                             side=side,shares=quantity,offset_bp=offset,limit_1e4=price))
        with (case/"orders.csv").open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)


def run(repo, work, case):
    input_dir, output_dir = work / (case+"_in"), work / (case+"_out")
    write_fixture(input_dir, case)
    child = subprocess.run([sys.executable, "-I", "-S", "-B", repo / MODULE / "run.py", input_dir, output_dir],
                           capture_output=True, text=True)
    fills = oracle.index(oracle.records(output_dir/"fills.csv")[1], "case_id")
    return child, fills, output_dir


def assert_unresolved(output, changed, reason):
    header, rows = oracle.records(output / "ledger.csv")
    ledger = oracle.index(rows, "case_id")
    assert header == oracle.ACCOUNT
    for key in changed:
        row = ledger[key]
        assert row["basis"] == "UNRESOLVED" and row["reason"] == reason
        assert not row["mark_usd"] and all(not row[field] for field in header[11:])
        if row["side"] == "SELL":
            assert row["initial_settled_usd"] == "0" and not row["initial_nav_usd"]
        elif reason == "ARRIVAL":
            assert oracle.F(row["initial_settled_usd"]) > 0
            assert row["initial_settled_usd"] == row["initial_reserved_usd"] == row["initial_nav_usd"]
        else:
            assert all(not row[field] for field in header[8:11])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        good, base, base_out = run(args.repo, root, "base")
        assert good.returncode == 0, good.stderr
        assert len(base) == 2592
        for direction in ("BUY", "SELL"):
            key = f"AMZN-36000-{direction}-100-0-0"
            assert base[key]["status"] == "FULL" and Fraction(base[key]["visible_shares"]) == 100
            assert base[f"AMZN-36000-{direction}-500-0-0"]["status"] == "PARTIAL"
            assert base[f"AMZN-36000-{direction}-500-10-0"]["reason"] == "DEPTH"
        print("PASS synthetic grid both directions, inclusive top and strict depth boundary")
        stale, altered, stale_out = run(args.repo, root, "halted_arrival")
        assert stale.returncode == 0, stale.stderr
        changed = {key for key in base if base[key] != altered[key]}
        wanted = {k for k in base if k.startswith("AMZN-36000-") and k.endswith("-100")}
        assert changed == wanted and len(changed) == 24
        for k in changed:
            row = altered[k]
            assert (row["status"],row["reason"]) == ("UNKNOWN","ARRIVAL")
            assert all(not row[f] for f in oracle.FIELDS[2:-1])
        assert_unresolved(stale_out, changed, "ARRIVAL")
        print("PASS one halted arrival affects exactly its 24 cases, all numeric fill fields blank")
        invalid_signal, altered, signal_out = run(args.repo, root, "halted_signal")
        assert invalid_signal.returncode == 0, invalid_signal.stderr
        changed = {key for key in base if base[key] != altered[key]}
        assert changed == {k for k in base if k.startswith("AMZN-36000-")} and len(changed) == 72
        for k in changed:
            row = altered[k]
            assert (row["status"], row["reason"]) == ("UNKNOWN", "SIGNAL")
            assert all(not row[f] for f in oracle.FIELDS[2:-1])
        assert_unresolved(signal_out, changed, "SIGNAL")
        print("PASS one halted signal affects exactly its 72 cases, SIGNAL takes precedence")
        for mutation in ("late_clock", "limit_follows_arrival", "missing_symbol"):
            bad, altered, failed_out = run(args.repo, root, mutation)
            assert bad.returncode != 0, mutation
            assert len(altered) == 2592
            assert all(altered[k] == base[k] for k in base if k.startswith(("INTC-","MSFT-")))
            if mutation == "missing_symbol":
                assert all(row["status"] == "UNKNOWN" and row["reason"] == "SIGNAL"
                           for key, row in altered.items() if key.startswith("AMZN-"))
            diagnostic = bad.stdout + bad.stderr
            for name in ("diagnostics.json", "diagnostic.json", "summary.json", "report.json"):
                f = failed_out/name
                if f.is_file():
                    diagnostic += f.read_text()
            assert "STOP" in diagnostic, mutation
            print(f"PASS STOP {mutation}; 1728 independent INTC/MSFT cases retained")


if __name__ == "__main__":
    main()
