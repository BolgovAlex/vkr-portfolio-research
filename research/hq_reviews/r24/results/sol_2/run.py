"""Контрольные исполнения и счет первого закрытия для R24 / Sol 2"""

import argparse
from collections import defaultdict
import csv
from dataclasses import astuple
from fractions import Fraction
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from controls import CONTROL_HEADER, DATES, MODES, RADII, controls, load_orders
from inputs import load, require, stop
from ledger import Position, anchor, flows_for, opening_account, post, validate_archive


LEDGER_HEADER = (
    "signal", "execution", "model", "radius", "mode", "status", "reason",
    "signal_cash_usd", "signal_equity_usd", "signal_rights_usd", "signal_nav_usd",
    "buy_requested", "buy_filled", "buy_canceled", "sell_requested", "sell_filled", "sell_canceled",
    "reserved_usd", "free_after_reserve_usd", "buy_gross_usd", "buy_fee_usd", "buy_debit_usd",
    "released_reserve_usd", "cash_before_payment_usd", "sell_gross_usd", "sell_fee_usd",
    "sales_pending_usd", "payment_after_trades_usd", "closing_cash_usd", "closing_rights_usd",
    "opening_positions_at_close_usd", "closing_equity_usd", "walk_usd", "fee_usd", "nav_usd",
    "nav_from_positions_usd", "nav_from_archive_usd",
)
SCENARIOS = tuple(sorted((radius, mode) for radius in RADII for mode in MODES))
DATA_ERRORS = (ValueError, KeyError, TypeError, ZeroDivisionError)


def packet_row(key, account, flows, posting):
    from_archive = account.archive_nav + account.archive_fee - flows.walk - posting.fee
    require(from_archive == posting.nav, "nav_from_archive")
    return (
        *key, "PASS", "", account.cash, account.signal_equity, account.signal_rights, account.signal_nav,
        flows.buy.requested, flows.buy.filled, flows.buy.canceled,
        flows.sell.requested, flows.sell.filled, flows.sell.canceled,
        account.reserve, posting.free_after_reserve, flows.buy.gross, flows.buy.fee, posting.buy_debit,
        posting.released, posting.cash_before_payment, flows.sell.gross, flows.sell.fee,
        posting.pending, account.payment, posting.cash, posting.rights,
        account.before_trade_close_equity, posting.equity, flows.walk, posting.fee, posting.nav,
        anchor(account) - flows.walk - posting.fee, from_archive,
    )


def stopped_row(key, why):
    return (*key, "STOP", why, *("" for _ in LEDGER_HEADER[7:]))


def book_results(data, orders, checks, bad_pools, issues):
    results = []
    archive_count = 0
    by_packet = defaultdict(list)
    by_scenario = defaultdict(list)
    for order in orders:
        by_packet[order.model, order.signal, order.execution].append(order)
    for check in checks:
        by_scenario[check.model, check.execution, check.radius, check.mode].append(check)

    for signal, execution in DATES.items():
        for model in "BHM":
            key = signal, execution, model
            metadata = dict(signal=signal, execution=execution, model=model)
            packet = model, signal, execution
            request = by_packet[packet]
            original_orders = {k for k in data.known_orders if (k[0], k[3]) == (execution, model)}
            position_keys = {k for k in data.positions if k[:3] == packet}
            try:
                require(len(data.known_orders) == 67 and original_orders == {o.key for o in request},
                        "unproved_order_keys")
                require(not any(k[:3] in bad_pools for k in original_orders), "unproved_shared_pool")
                require(len(data.known_positions) == 106 and
                        {k for k in data.known_positions if k[:3] == packet} == position_keys,
                        "unproved_position_keys")
                require(packet in data.accounts and (model, signal) in data.opening, "missing_account")
                positions = {}
                for pkey in sorted(position_keys):
                    row = data.positions[pkey]
                    positions[pkey[3]] = Position(int(row["held"]), Fraction(row["signal_mark_usd"]),
                                                  Fraction(row["close_usd"]))
                account = opening_account(data.accounts[packet], data.opening[model, signal], positions, request)
                zero = by_scenario[model, execution, "0", "FULL_CAP"]
                zero_flows = flows_for(positions, request, zero)
                zero_posting = post(account, zero_flows)
                validate_archive(account, request, zero, zero_posting)
                zero_row = packet_row((*key, "0", "FULL_CAP"), account, zero_flows, zero_posting)
                archive_count += 1
            except DATA_ERRORS as exc:
                why = str(exc)
                stop(issues, "ledger", why, **metadata)
                results.extend(stopped_row((*key, radius, mode), why) for radius, mode in SCENARIOS)
                continue
            for radius, mode in SCENARIOS:
                case_key = *key, radius, mode
                if (radius, mode) == ("0", "FULL_CAP"):
                    results.append(zero_row)
                    continue
                try:
                    flows = flows_for(positions, request, by_scenario[model, execution, radius, mode])
                    results.append(packet_row(case_key, account, flows, post(account, flows)))
                except DATA_ERRORS as exc:
                    why = str(exc)
                    stop(issues, "ledger", why, **metadata, radius=radius, mode=mode)
                    results.append(stopped_row(case_key, why))
    return results, archive_count


def evaluate(data):
    orders, order_issues = load_orders(data.orders, data.known_orders)
    issues = [*data.issues, *order_issues]
    bad_pools = {
        (d["execution"], d["security_id"], d["side"])
        for d in issues if d["source"] == "orders.csv" and all(d.get(k) for k in ("execution", "security_id", "side"))
    }
    checks = controls(orders, bad_pools)
    ledger, archives = book_results(data, orders, checks, bad_pools, issues)
    valid = sum(row[5] == "PASS" for row in ledger)
    if not issues and (len(checks), len(ledger), valid, archives) != (670, 60, 60, 6):
        stop(issues, "coverage", "incomplete_release")
    status = {
        "status": "STOP" if issues else "PASS",
        "control_rows": len(checks),
        "ledger_rows": len(ledger),
        "verified_ledgers": valid,
        "verified_archive_packages": archives,
        "diagnostics": issues,
        "market_depth": {"status": "UNKNOWN", "reason": "missing_synchronous_order_book", "archived_orders": 67},
    }
    return checks, ledger, status


def write_csv(path, header, rows):
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True)
    try:
        checks, ledger, status = evaluate(load(args.input))
    except (*DATA_ERRORS, OSError, csv.Error):
        checks = []
        ledger = [
            stopped_row((signal, execution, model, radius, mode), "input_provenance")
            for signal, execution in DATES.items() for model in "BHM" for radius, mode in SCENARIOS
        ]
        status = {"status": "STOP", "control_rows": 0, "ledger_rows": len(ledger), "verified_ledgers": 0,
                  "verified_archive_packages": 0, "diagnostics": [{"status": "STOP", "reason": "input_provenance"}],
                  "market_depth": {"status": "UNKNOWN", "reason": "missing_synchronous_order_book", "archived_orders": 67}}
    write_csv(args.output / "controls.csv", CONTROL_HEADER, map(astuple, checks))
    write_csv(args.output / "ledger.csv", LEDGER_HEADER, ledger)
    (args.output / "status.json").write_text(json.dumps(status, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
                                             encoding="utf-8")
    print(f"{status['status']} controls={status['control_rows']} ledgers={status['verified_ledgers']} "
          f"archive_packages={status['verified_archive_packages']}")
    return int(status["status"] != "PASS")


if __name__ == "__main__":
    sys.exit(main())
