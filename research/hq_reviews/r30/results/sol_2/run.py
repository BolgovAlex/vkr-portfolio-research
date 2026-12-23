#!/usr/bin/env python3
"""Воспроизводимая проверка одной сессии Sol 2 в R30"""

import argparse
from collections import Counter
import csv
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r30.results.sol_2 import pinned


DAILY = ("path", "slot", "model", "signal", "date", "mode", "status", "previous_date",
         "account_before_sha256", "queue_before_sha256", "account_sha256", "queue_sha256", "snapshot_sha256",
         "day_sha256", "result_sha256", "outcomes", "rejections", "events", "open_rights", "inventory_sha256",
         "cash_model_usd", "pending_usd", "rights_usd", "equity_usd", "nav_usd")
HANDOFF = ("path", "model", "signal", "previous_slot", "snapshot_sha256", "inventory_sha256",
           "bound_reference_sha256", "ledger_positions")
CASES = ("case", "path", "date", "status", "through", "committed", "vrsk_shares", "mrk_shares",
         "outcomes", "rejections", "events", "conditions_applied", "cash_model_usd", "pending_usd", "rights_usd",
         "account_before_sha256", "queue_before_sha256", "account_after_sha256", "queue_after_sha256",
         "day_sha256", "result_sha256", "reasons")
CONDITIONS = ("case", "path", "model", "signal", "date", "security_id", "type", "origin", "source_status",
              "action", "action_status", "reason", "applied", "queue_sha256", "proof_sha256")
ISSUES = ("case", "path", "model", "signal", "date", "security_id", "type", "origin", "status",
          "source_status", "action", "reason")
SOURCE = ("signal", "date", "security_id", "symbol", "price", "event", "reason", "authorization")


def write(path, fields, records):
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


def source_status(pins):
    rows = pins.table(pinned.R30/"inputs/gaps.csv")
    key = ("signal", "date", "security_id")
    expected = pinned.index(pins.table(pinned.R29/"inputs/dependencies.csv"), *key)
    if len(pinned.index(rows, *key)) != 43 or len(expected) != 43 or any(
        r["price"] != "UNKNOWN" or r["authorization"] != "NONE" or
        r["event"] != expected[tuple(r[k] for k in key)]["event"] for r in rows
    ) or sum(r["event"] == "STOP" for r in rows) != 14:
        raise ValueError("unmatched_source_status")
    return rows


def case_receipt(label, result, opening, vrsk, mrk):
    from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger

    doc = pinned.decode(result.day) if result.day else {}
    value = result.valuation
    end = result.pin if result.committed else None
    old = pinned.decode(opening.account)
    return dict(case=label, path=doc.get("slot", {}).get("path") or (result.issues[0].get("path") if result.issues else ""),
                date=doc.get("date") or (result.issues[0].get("date") if result.issues else ""),
                status=result.status, through=result.through, committed=result.committed, vrsk_shares=vrsk,
                mrk_shares=mrk, outcomes=len(result.outcomes), rejections=sum(t.shares == 0 for t in result.outcomes),
                events=len(result.events), conditions_applied=sum(r["applied"] for r in result.conditions),
                cash_model_usd=ledger.text(value.settled if value else ledger.money(old["cash"])),
                pending_usd=ledger.text(value.unsettled if value else sum(ledger.money(s["net"]) for s in old["queue"])),
                rights_usd=ledger.text(value.rights if value else sum(ledger.money(r["amount"]) for r in old["rights"])),
                account_before_sha256=pinned.digest(opening.account), queue_before_sha256=pinned.digest(opening.queue),
                account_after_sha256=end.account_sha256 if end else "", queue_after_sha256=end.queue_sha256 if end else "",
                day_sha256=result.day_sha256, result_sha256=result.result_sha256,
                reasons="|".join(sorted({r["reason"] for r in result.issues})))


def run(root, out):
    report, synthetic, conditions, issues, source = None, [], [], [], []
    summary = dict(status="STOP", calendar_experiment="NOT_GRANTED", new_orders=0, new_searches=0,
                   annual_path="NOT_RUN", annual_risk="NOT_RUN", annual_inputs="UNKNOWN", actual_cash="UNKNOWN")
    try:
        pins = pinned.Pins(root)
        source = source_status(pins)
        pins.modules()
        from research.hq_reviews.r30.results.sol_2 import bridge, cases, replay

        actor = bridge.Bridge(root)
        report = replay.ArchiveReport()
        replay.archive(actor, report)
        for check in (cases.june_cases, cases.sale_cases):
            for label, result, opening, vrsk, mrk in check(actor):
                synthetic.append(case_receipt(label, result, opening, vrsk, mrk))
                conditions.extend(dict(row, case=label) for row in result.conditions)
                issues.extend(dict(row, case=label) for row in result.issues)
        summary.update(status="PASS", archived_daily_rows=len(report.daily),
                       archived_sessions=sum(row["status"] == "PASS" for row in report.daily),
                       archived_outcomes=report.outcomes, archived_rejections=report.rejections,
                       archived_events=len(report.events), handoffs=len(report.handoffs),
                       synthetic_cases=dict(Counter(row["status"] for row in synthetic)),
                       source_event_stop=sum(row["event"] == "STOP" for row in source),
                       source_price_unknown=sum(row["price"] == "UNKNOWN" for row in source))
    except (ValueError, KeyError, TypeError, OSError, AssertionError, csv.Error) as error:
        detail = getattr(error, "issue", None) or dict(status="STOP", reason=str(error) if not isinstance(error, OSError)
                                                      else error.strerror)
        issues.append(dict(detail, case="verification"))
    write(out/"daily.csv", DAILY, report.daily if report else [])
    write(out/"handoffs.csv", HANDOFF, report.handoffs if report else [])
    write(out/"cases.csv", CASES, synthetic)
    write(out/"conditions.csv", CONDITIONS, conditions)
    write(out/"issues.csv", ISSUES, [*(report.issues if report else []), *issues])
    write(out/"source_status.csv", SOURCE, source)
    (out/"status.json").write_text(json.dumps(summary, indent=2, sort_keys=True)+"\n", encoding="utf-8")
    print(json.dumps(summary, sort_keys=True))
    return int(summary["status"] != "PASS")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True)
    return run(args.root, args.output)


if __name__ == "__main__":
    sys.exit(main())
