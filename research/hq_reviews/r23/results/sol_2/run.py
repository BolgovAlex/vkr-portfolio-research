"""Видимое исполнение и сверка счета Sol 2 на подготовленной сетке R23."""
import argparse
from collections import Counter
import csv
from dataclasses import astuple
from fractions import Fraction
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from accounting import TICK, exact_text, open_account, settle, sweep, unavailable
from market_inputs import load


FILL_HEADER = ("case_id", "status", "visible_shares", "unfilled_visible", "gross_usd", "fee_usd", "vwap_usd", "reason")
LEDGER_HEADER = (
    "case_id", "status", "reason", "basis", "side", "requested_shares", "mark_usd", "initial_shares",
    "initial_settled_usd", "initial_reserved_usd", "initial_nav_usd", "final_shares", "final_settled_usd",
    "final_unsettled_usd", "released_reserve_usd", "final_nav_usd", "nav_change_usd", "mark_effect_usd", "fee_usd",
)
GROUP_HEADER = ("symbol", "delay_ms", "cases", "full", "partial", "reject", "unknown_depth",
                "unknown_signal", "unknown_arrival", "final_balances", "visible_balances")


def simulate(case):
    order, signal, arrival = case.order, case.signal, case.arrival
    signal_ok = signal is not None and signal.status == "OK" and order.limit_1e4 is not None
    if not signal_ok:
        return unavailable("SIGNAL"), open_account(order, False, None)
    if arrival is None or arrival.status != "OK":
        return unavailable("ARRIVAL"), open_account(order, True, None)
    face = arrival.asks if order.side == "BUY" else arrival.bids
    fill, _ = sweep(order.side, order.shares, order.limit_1e4, face)
    mark = Fraction(arrival.asks[0][0] + arrival.bids[0][0], 2 * TICK)
    return fill, open_account(order, True, mark)


def ledger_row(order, fill, basis, opening, closing=None):
    before = (opening.mark, opening.shares, opening.settled, opening.reserved, opening.nav)
    after = astuple(closing) if closing is not None else (None,) * 8
    return (order.case_id, fill.status, fill.reason, basis, order.side, order.shares, *before, *after)


def write_csv(path, header, rows):
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(header)
        for row in rows:
            writer.writerow(map(exact_text, row))


def evaluate(cases, diagnostics):
    fills, ledger, visible = [], [], []
    counts = {}
    for case in sorted(cases, key=lambda x: x.order.case_id):
        order = case.order
        group = counts.setdefault((order.symbol, order.delay_ms), Counter())
        group["cases"] += 1
        fill, opening = simulate(case)
        fills.append((order.case_id, *astuple(fill)))
        group[fill.status if fill.status != "UNKNOWN" else f"unknown_{fill.reason.lower()}"] += 1
        closing = None
        if fill.visible_shares is not None:
            try:
                closing = settle(order, fill, opening)
            except ValueError as exc:
                diagnostics.append({"status":"STOP", "source":"ledger", "symbol":order.symbol,
                                    "key":order.case_id, "reason":str(exc)})
        if closing is None or fill.status == "UNKNOWN":
            ledger.append(ledger_row(order, fill, "UNRESOLVED", opening))
        else:
            ledger.append(ledger_row(order, fill, "FINAL", opening, closing))
            group["final_balances"] += 1
        if fill.reason == "DEPTH" and closing is not None:
            visible.append(ledger_row(order, fill, "VISIBLE_ONLY", opening, closing))
            group["visible_balances"] += 1
    groups = []
    for key, group in sorted(counts.items()):
        groups.append((*key, group["cases"], group["FULL"], group["PARTIAL"], group["REJECT"],
                       group["unknown_depth"], group["unknown_signal"], group["unknown_arrival"],
                       group["final_balances"], group["visible_balances"]))
    return fills, ledger, visible, groups


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        args.output.mkdir(parents=True)
    except OSError:
        print("STOP new_output_directory_required", file=sys.stderr)
        return 1
    cases, issues = load(args.input)
    diagnostics = list(issues)
    fills, ledger, visible, groups = evaluate(cases, diagnostics)
    status = "STOP" if diagnostics else "PASS"
    totals = Counter(row[1] for row in fills)
    unknown = Counter(row[-1] for row in fills if row[1] == "UNKNOWN")
    try:
        write_csv(args.output / "fills.csv", FILL_HEADER, fills)
        write_csv(args.output / "ledger.csv", LEDGER_HEADER, ledger)
        write_csv(args.output / "visible_ledger.csv", LEDGER_HEADER, visible)
        write_csv(args.output / "coverage.csv", GROUP_HEADER, groups)
        receipt = {"status": status, "cases": len(fills), "classifications": dict(totals), "unknown": dict(unknown),
                   "final_balances": sum(row[3] == "FINAL" for row in ledger),
                   "visible_balances": len(visible), "diagnostics": diagnostics}
        (args.output / "status.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                                                 encoding="utf-8")
    except OSError:
        print("STOP output_write_failed", file=sys.stderr)
        return 1
    print(f"{status} cases={len(fills)} final={receipt['final_balances']} visible={len(visible)} "
          f"UNKNOWN={sum(unknown.values())} diagnostics={len(diagnostics)}")
    if diagnostics:
        for record in diagnostics:
            print(json.dumps(record, ensure_ascii=False, sort_keys=True), file=sys.stderr)
    return int(bool(diagnostics))


if __name__ == "__main__":
    sys.exit(main())
