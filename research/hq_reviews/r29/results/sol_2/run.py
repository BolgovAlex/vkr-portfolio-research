#!/usr/bin/env python3
"""Авторская проверка передачи условий Terra B в R29"""

import argparse
import csv
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r29.results.sol_2 import pinned


CONSUMPTION = ("case", "slot", "path", "model", "signal", "date", "security_id", "type", "origin",
               "source_status", "source_reason", "native_reason", "scope", "action", "action_status", "reason",
               "applied", "queue_sha256", "source_queue_sha256", "proof_sha256", "evidence_sha256",
               "resolver_called", "window_status",
               "last_valuation", "nav_usd", "cash_model_usd", "pending_usd", "rights_usd", "equity_usd",
               "snapshot_sha256", "handoff")
ARCHIVE = ("phase", "path", "model", "mode", "signal", "through", "rows_with_initial", "start_sha256",
           "snapshot_sha256", "status")
ISSUES = ("case", "slot", "path", "model", "signal", "date", "security_id", "type", "origin", "status",
          "source_status", "action", "reason")
SOURCE = ("signal", "date", "security_id", "symbol", "price", "event", "issue", "authorization")


def write(path, fields, records):
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


def account(result):
    from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger

    daily = result.last_valuation
    amounts = ("nav", "settled", "unsettled", "rights", "equity")
    columns = ("nav_usd", "cash_model_usd", "pending_usd", "rights_usd", "equity_usd")
    values = {column: ledger.text(getattr(daily, field)) for column, field in zip(columns, amounts)} if daily else {}
    return dict(**values, last_valuation=daily.date if daily else "", window_status=result.status,
                snapshot_sha256=result.checkpoint_sha256 or "", handoff="PRESENT" if result.handoff else "NONE")


def run(root, out):
    archived, source, consumed, issues, cases = [], {}, [], [], []
    try:
        pins = pinned.manifest()
        for path in pins:
            if path.endswith(".py"):
                pinned.read(root, path, pins)
        _, source = pinned.source_keys(root, pins)
        from research.hq_reviews.r29.results.sol_2 import verification

        book = verification.FixtureBook(root)
        source = book.gaps
        archived = verification.archive(book)
        for case, sample, result in verification.cases(book):
            cases.append((case, sample, result))
            receipt = account(result)
            for row in result.conditions:
                # Хеш проверенного пакета берется из того набора, с которым вызван модуль
                day = row["date"]
                pin = sample.used_pins.get(day)
                consumed.append(dict(**row, **receipt, case=case, slot=result.slot,
                                     evidence_sha256=pin.evidence_sha256 if pin else "",
                                     resolver_called=day in sample.verifier.calls))
            issues.extend(dict(**row, case=case, slot=result.slot, path=result.path) for row in result.issues)
        summary = verification.summary(cases, archived, source)
    except (ValueError, KeyError, TypeError, OSError, AssertionError, csv.Error) as error:
        reason = error.strerror if isinstance(error, OSError) else str(error)
        issues.append(dict(case="verification", status="STOP", reason=reason or type(error).__name__))
        summary = dict(status="STOP", calendar_experiment="NOT_GRANTED", new_orders=0, new_searches=0,
                       annual_path="NOT_RUN", annual_risk="NOT_RUN", annual_inputs="UNKNOWN", actual_cash="UNKNOWN")
    write(out/"archive.csv", ARCHIVE, archived)
    write(out/"consumption.csv", CONSUMPTION, consumed)
    write(out/"issues.csv", ISSUES, issues)
    write(out/"source_status.csv", SOURCE, (source[key] for key in sorted(source)))
    (out/"status.json").write_text(json.dumps(summary, indent=2, sort_keys=True)+"\n", encoding="utf-8")
    print(json.dumps(summary, sort_keys=True))
    return int(summary["status"] != "PASS")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True)
    return run(args.root.resolve(), args.output)


if __name__ == "__main__":
    sys.exit(main())
