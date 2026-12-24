#!/usr/bin/env python3
"""Проверка удержания трех счетов по 28.02 включительно"""

import argparse
import csv
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r33.results.sol_2 import pinned


DAILY = ("path", "model", "slot", "signal", "date", "previous_date", "status", "scope", "authorization", "mode",
         "account_before_sha256", "queue_before_sha256", "account_sha256", "queue_sha256", "snapshot_sha256",
         "day_sha256", "source_day_sha256", "prices_day_sha256", "carried_terms", "session_terms", "held_securities",
         "equity_usd", "cash_model_usd", "pending_sales_usd", "open_rights_usd", "nav_usd", "nav_change_usd",
         "new_rights_usd", "cash_payments_usd", "released_sales_usd", "new_events", "payment_events", "released_sales",
         "sales_due_on_day", "sales_due_dates", "sale_release_dates", "pending_sale_release_dates",
         "open_right_payment_dates", "paid_origins")
NEXT = ("path", "model", "previous_slot", "next_slot", "date", "mode", "authorization", "account_sha256",
        "snapshot_sha256", "queue_sha256", "inventory_sha256", "forecast_sha256", "open_rights", "nav_usd")
CHECKS = ("case", "scope", "authorization", "date", "status", "through", "provider_calls",
          "account_before", "queue_before", "account_after", "queue_after", "reason")
ISSUES = ("case", "scope", "authorization", "path", "model", "signal", "date", "through", "security_id",
          "type", "origin", "status", "source_status", "action", "reason")


def emit(path, fields, records):
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


def run(root, out):
    report, checks, issues = None, [], []
    summary = dict(status="STOP", scope="FIXED_HOLDINGS", authorization="NOT_GRANTED", opening=pinned.FIRST,
                   last_allowed=pinned.LAST, actual_cash="UNKNOWN", annual_path="NOT_RUN", annual_risk="NOT_RUN",
                   new_searches=0, new_orders=0, new_commissions_usd="0", provider="LOCAL_FIXTURE")
    try:
        pins = pinned.Pins(root)
        pins.read(pinned.R33/"inputs/kit.csv")
        prior = json.loads(pins.read(pinned.R32/"results/sol_2/output/status.json"))
        summary.update(prior_source_event_stop=prior["source_event_stop"],
                       prior_source_price_unknown=prior["source_price_unknown"])
        pins.modules()
        from research.hq_reviews.r33.results.sol_2 import carry, cases, fixtures, replay

        actor = carry.context(root)
        days, starting = fixtures.prepare(actor.bridge, pins)
        report = replay.Report()
        replay.run_fixed(root, actor, days, starting, report)
        for row, result in cases.probes(root, actor, days, report):
            checks.append(row)
            issues.extend(dict(issue, case=row["case"], scope="TEST_ONLY", authorization="NOT_GRANTED")
                          for issue in result.issues)
        if report.refused:
            summary["status"] = "STOP" if any(r["status"] == "STOP" for r in report.refused) else "UNKNOWN"
            summary["stopped_books"] = report.refused
        else:
            replay.verify(report)
            summary["status"] = "PASS"
            summary["held_sessions_per_book"] = 18
        summary.update(accounts=len(starting), daily_rows=len(report.daily),
                       handoffs=len(report.next), new_right_events=sum(r["new_events"] for r in report.daily),
                       payment_events=sum(r["payment_events"] for r in report.daily),
                       release_dates=sorted({r["sale_release_dates"] for r in report.daily if r["sale_release_dates"]}),
                       isolated_refusals=len(checks), final_nav_usd={r["model"]: r["nav_usd"] for r in report.next})
    except (ValueError, KeyError, TypeError, OSError, AssertionError, csv.Error) as error:
        issue = getattr(error, "issue", None) or dict(status="STOP", action="verification",
                    reason=error.strerror if isinstance(error, OSError) else str(error))
        issues.append(dict(issue, case="verification"))
    emit(out/"daily.csv", DAILY, report.daily if report else [])
    emit(out/"next.csv", NEXT, report.next if report else [])
    emit(out/"checks.csv", CHECKS, checks)
    emit(out/"issues.csv", ISSUES, [*(report.issues if report else []), *issues])
    (out/"status.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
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
