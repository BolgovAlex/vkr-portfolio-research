#!/usr/bin/env python3
"""Проверить накопление условий по сессиям в R31"""

import argparse
import csv
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r31.results.sol_2 import pinned


DAILY = ("path", "slot", "model", "signal", "date", "mode", "status", "previous_date",
         "account_before_sha256", "queue_before_sha256", "account_sha256", "queue_sha256", "snapshot_sha256",
         "day_sha256", "result_sha256", "source_terms_sha256", "origin_tape_sha256", "carried_terms", "session_terms",
         "outcomes", "rejections", "events", "open_rights", "inventory_sha256", "cash_model_usd", "pending_usd",
         "rights_usd", "equity_usd", "nav_usd", "r30_control", "prefix_with_future_files_removed")
JUNE = ("case", "scope", "authorization", "date", "vrsk_shares", "mrk_shares", "status", "through", "applied",
        "committed", "new_right_usd", "account_before", "account_after", "queue_before", "queue_after")
CASES = ("case", "scope", "authorization", "date", "status", "through", "committed", "security_id", "planned",
         "right_amount_usd", "paid_usd", "account_before", "account_after", "queue_before", "queue_after")
SOURCE = ("signal", "date", "security_id", "price_status", "event_status", "authorization")
ISSUES = ("case", "scope", "authorization", "path", "model", "signal", "date", "through",
          "reported_path", "reported_model", "reported_signal", "reported_date", "security_id", "type",
          "origin", "status", "source_status", "action", "reason")
CONDITIONS = ("case", "scope", "authorization", "condition_scope", "path", "model", "signal", "date",
              "security_id", "type", "origin",
              "source_status", "action", "action_status", "reason", "applied", "queue_sha256", "proof_sha256")


def emit(path, fields, records):
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


def json_file(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def source_control(pins):
    rows = pins.table(pinned.R30/"results/terra_a/output/prices.csv")
    keys = ("signal", "date", "security_id")
    source = pinned.index(rows, *keys)
    blocked = pinned.index(pins.table(pinned.R31/"inputs/events.csv"), *keys)
    stops = {key for key, row in source.items() if row["event_status"] == "STOP"}
    if not (len(rows) == 43 and len(stops) == 14 and blocked.keys() == stops and
            all(r["price_status"] == "UNKNOWN" and r["authorization"] == "NONE" for r in rows) and
            all(r["source_event"] == "STOP" and r["source_price"] == "UNKNOWN" for r in blocked.values())):
        raise ValueError("unmatched_stop_unknown_sources")
    return [source[key] for key in sorted(source)]


def run(root, out):
    report, notices, acts, june, trials, source = None, [], [], [], [], []
    prefix, example = {"status": "UNKNOWN"}, {"status": "UNKNOWN"}
    status = dict(status="STOP", calendar_experiment="NOT_GRANTED", new_orders=0, new_searches=0,
                  annual_path="NOT_RUN", annual_risk="NOT_RUN", annual_inputs="UNKNOWN", actual_cash="UNKNOWN")

    def observe(label, result):
        context = dict(case=label, scope="TEST_ONLY", authorization="NOT_GRANTED")
        notices.extend(row | context for row in result.issues)
        acts.extend((row | context) | dict(condition_scope=row["scope"]) for row in result.conditions)

    try:
        pins = pinned.Pins(root)
        source = source_control(pins)
        pins.verify_dependencies()
        from research.hq_reviews.r30.results.sol_2.bridge import Bridge
        from research.hq_reviews.r31.results.sol_2 import cases, replay
        from research.hq_reviews.r31.results.sol_2.source import EventSource

        actor = Bridge(root)
        available = EventSource(actor, pins)
        report = replay.Replay()
        with TemporaryDirectory() as work:
            prefix = replay.check_physical_cut(actor, pins, available, Path(work)/"days", report)
        for row, result in cases.june(actor, pins, available):
            june.append(row)
            observe(row["case"], result)
        pair, example, month = cases.month_boundary(actor, available)
        trials.extend(month)
        for action in (cases.last_day, cases.unknown_rate):
            row, result = action(actor, available)
            trials.append(row)
            observe(row["case"], result)
        row, result = cases.lost_old_right(actor, available, pair[0])
        trials.append(row)
        observe(row["case"], result)
        status.update(status="PASS", archive_daily_rows=len(report.daily), archive_sessions=len(report.daily)-3,
                      archive_outcomes=sum(row["outcomes"] for row in report.receipts), archive_events=len(report.events),
                      next_signals=len(report.transfers), january_rows=prefix["january_rows"],
                      future_term_rows_removed=prefix["physical_terms_removed"], june_cases=len(june),
                      standalone_cases=len(trials), source_event_stop=sum(row["event_status"] == "STOP" for row in source),
                      source_price_unknown=len(source))
    except (ValueError, KeyError, TypeError, OSError, AssertionError, csv.Error) as error:
        detail = getattr(error, "issue", None) or dict(status="STOP", action="verification",
                    reason=error.strerror if isinstance(error, OSError) else str(error))
        notices.append(dict(detail, case="verification"))
    emit(out/"daily.csv", DAILY, report.daily if report else [])
    emit(out/"june.csv", JUNE, june)
    emit(out/"cases.csv", CASES, trials)
    emit(out/"issues.csv", ISSUES, [*(report.issues if report else []), *notices])
    emit(out/"conditions.csv", CONDITIONS, acts)
    emit(out/"source_status.csv", SOURCE, source)
    json_file(out/"prefix.json", prefix)
    json_file(out/"handoff_example.json", example)
    json_file(out/"status.json", status)
    print(json.dumps(status, sort_keys=True))
    return int(status["status"] != "PASS")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True)
    return run(args.root, args.output)


if __name__ == "__main__":
    sys.exit(main())
