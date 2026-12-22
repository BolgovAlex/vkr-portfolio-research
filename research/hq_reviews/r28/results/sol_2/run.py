"""Авторская проверка сборки окна R28 / Sol 2"""

import argparse
from collections import Counter
import csv
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger
from research.hq_reviews.r27.results.sol_2 import inputs, window as r27
from research.hq_reviews.r28.results.sol_2.cases import own_nonempty, terminal, two_obstacles
from research.hq_reviews.r28.results.sol_2.verification import (
    BASE, FIELDS, INVENTORY_FIELDS, ISSUE_FIELDS, Proof, forecasts, inventory_fixtures,
    pilot, require, spec,
)


ERRORS = (ValueError, KeyError, TypeError, OSError, csv.Error, AssertionError)


def failure(scope, exc):
    if isinstance(exc, ledger.LedgerError):
        return dict(scope=scope, **exc.issue)
    return dict(scope=scope,status="STOP",action="verification",
                reason=(exc.strerror if isinstance(exc,OSError) else str(exc)) or type(exc).__name__)


def source_status(conditions, blockers):
    require(len(conditions) == len({(r["signal"],r["date"],r["security_id"]) for r in conditions}) == 43,
            "source_status", "gap_key_count")
    require(sum(int(r["blocked_events"]) for r in blockers) == 14, "source_status", "blocked_event_count")
    return [dict(scope="annual_data",source="R27/inputs/conditions.csv",status=r["source_action"],
                 source_status=r["price"]+"/"+r["event"],action="position_dependent_price_or_right",
                 signal=r["signal"],date=r["date"],security_id=r["security_id"],reason=r["cause"])
            for r in conditions]


def write(path, fields, records):
    path.write_bytes(r27.encode_csv(fields, ({k:ledger.text(r.get(k, "")) for k in fields} for r in records)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path)
    parser.add_argument("output",type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True)
    root, pins, proof = args.root, spec(), Proof()
    issues, artificial, inventory = [], [], []
    try:
        common_pins = inputs.verified_group(root,pins["files"]["common"])
        common = inputs.grid(root)
        hashes = forecasts(root,common)
        conditions = inputs.table(root,inputs.BASE/"inputs/conditions.csv")
        issues.extend(source_status(conditions,inputs.table(root,BASE/"inputs/blockers.csv")))
    except ERRORS as exc:
        issues.append(failure("common",exc))
    else:
        try:
            pilot(root,pins,common_pins,common,hashes,proof)
        except ERRORS as exc:
            issues.append(failure("pilot",exc))
        try:
            inventory = inventory_fixtures(root,common,hashes)
        except ERRORS as exc:
            issues.append(failure("inventory",exc))
        for test, parameters in (
            (own_nonempty,(root,common,hashes)), (two_obstacles,(common,conditions)), (terminal,(common,)),
        ):
            try:
                result = test(*parameters)
                if isinstance(result,tuple):
                    rows, stops = result
                    artificial.extend(rows if isinstance(rows,list) else [rows])
                    issues.extend(stops)
                else:
                    artificial.append(result)
            except ERRORS as exc:
                issues.append(failure("synthetic",exc))
    technical = [r for r in issues if r["scope"] not in ("annual_data","synthetic_expected")]
    coverage = (len(proof.daily),proof.prefix_rows,len(proof.states),proof.positions,
                proof.fills,proof.transfers,len(artificial),len(inventory))
    status = "STOP" if any(r["status"] == "STOP" for r in technical) else (
        "PASS" if coverage == (69,66,6,106,64,6,8,30) and not technical else "UNKNOWN")
    summary = dict(
        status=status,annual_inputs="UNKNOWN",actual_cash_available="UNKNOWN",search="NOT_RUN",
        pilot_daily_rows=len(proof.daily),prefix_rows_per_mode=proof.prefix_rows,signal_states=len(proof.states),
        signal_positions=proof.positions,archive_fills=proof.fills,continued_from_prefix=proof.transfers,
        archive_window_rows=len(proof.rows),synthetic_windows=len(artificial),inventory_fixtures=len(inventory),
        source_statuses=dict(Counter(r["status"] for r in issues if r["scope"]=="annual_data")),
        modes=list(ledger.MODES),
    )
    for name, fields, values in (
        ("windows",FIELDS,[*proof.rows,*artificial]), ("daily",ledger.DAILY_FIELDS,proof.daily),
        ("state",ledger.STATE_FIELDS,proof.states), ("inventory_checks",INVENTORY_FIELDS,inventory),
        ("issues",ISSUE_FIELDS,issues),
    ):
        write(args.output/(name+".csv"),fields,values)
    (args.output/"status.json").write_text(json.dumps(summary,indent=2,sort_keys=True)+"\n",encoding="utf-8")
    print(json.dumps(summary,sort_keys=True))
    return int(status != "PASS")


if __name__ == "__main__":
    sys.exit(main())
