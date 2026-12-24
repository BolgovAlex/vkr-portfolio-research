#!/usr/bin/env python3
"""Проверка посессионного входа Sol 2 на данных R32"""

import argparse
import csv
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r32.results.sol_2 import pinned


DAILY = ("path", "slot", "model", "signal", "date", "mode", "status", "scope", "previous_date",
         "account_before_sha256", "queue_before_sha256", "account_sha256", "queue_sha256", "snapshot_sha256",
         "day_sha256", "result_sha256", "source_day_sha256", "source_records", "provider_calls",
         "source_terms_sha256", "origin_tape_sha256", "carried_terms", "session_terms", "outcomes", "rejections",
         "events", "open_rights", "inventory_sha256", "cash_model_usd", "pending_usd", "rights_usd",
         "equity_usd", "nav_usd", "r31_control")
EVENT_ONLY = ("signal", "date", "scope", "authorization", "status", "records", "admitted", "source_stops",
              "blocked_keys", "source_sha256", "terms_sha256", "provider")
CARRY = ("case", "scope", "authorization", "date", "security_id", "origin", "planned", "source_records",
         "provider_calls", "before_right_usd", "after_right_usd", "paid_usd",
         "account_before", "queue_before", "account_after", "queue_after")
REFUSALS = ("case", "scope", "authorization", "date", "status", "through", "provider_calls", "reasons",
            "account_before", "queue_before", "account_after", "queue_after")
ISSUES = ("case", "scope", "authorization", "path", "model", "signal", "date", "through",
          "security_id", "type", "origin", "status", "source_status", "action", "reason")
SOURCE = ("signal", "date", "security_id", "price_status", "event_status", "authorization")


def emit(path, fields, records):
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


def json_file(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def original_status(pins):
    rows = pins.table(pinned.R31/"results/sol_2/output/source_status.csv")
    keys = ("signal", "date", "security_id")
    source = pinned.index(rows, *keys)
    control = pinned.index(pins.table(pinned.R32/"inputs/events.csv"), *keys)
    event_stops = {key for key, row in source.items() if row["event_status"] == "STOP"}
    if not (len(rows) == 43 and len(control) == 14 and event_stops == control.keys() and
            all(r["price_status"] == "UNKNOWN" and r["authorization"] == "NONE" for r in rows) and
            all(r["source"] == "STOP" and r["available"] == "UNKNOWN" for r in control.values())):
        raise ValueError("unmatched_stop_unknown_sources")
    return [source[key] for key in sorted(source)]


def run(root, out):
    report, notices, blocked, carry, rejected, source = None, [], [], [], [], []
    prefix = {"status": "UNKNOWN"}
    status = dict(status="STOP", calendar_experiment="NOT_GRANTED", new_orders=0, new_searches=0,
                  annual_path="NOT_RUN", annual_risk="NOT_RUN", actual_cash="UNKNOWN", annual_inputs="UNKNOWN",
                  provider="LOCAL_FIXTURE")
    try:
        pins = pinned.Pins(root)
        source = original_status(pins)
        pins.verify_modules()
        # Эти данные читает и подготовка штаба, которая применяет свою опись R32
        for path in (pinned.R32/"inputs/kit.csv", pinned.R32/"source_days.csv", pinned.R31/"inputs/events.csv"):
            pins.read(path)
        from research.hq_reviews.r30.results.sol_2.bridge import Bridge
        from research.hq_reviews.r31.results.sol_2.replay import Replay
        from research.hq_reviews.r32.results.sol_2 import cases, fixtures, replay

        actor = Bridge(root)
        prepared = fixtures.prepare(actor, pins)
        report = Replay()
        with TemporaryDirectory() as work:
            directory = Path(work)
            prefix, february = replay.short(actor, pins, prepared, directory, report)
            for record in cases.carry(actor, prepared, february):
                carry.append(record)
            for record, issues in cases.event_only(actor, prepared, directory):
                blocked.append(record)
                notices.extend(dict(row, case="event_only", scope="TEST_ONLY", authorization="NOT_GRANTED")
                               for row in issues)
        for label in cases.REFUSALS:
            record, result = cases.refusal(actor, prepared, label)
            rejected.append(record)
            notices.extend(dict(row, case=label, scope="TEST_ONLY", authorization="NOT_GRANTED") for row in result.issues)
        status.update(status="PASS", short_daily_rows=len(report.daily), short_sessions=len(report.daily)-3,
                      short_outcomes=sum(row["outcomes"] for row in report.receipts), short_events=len(report.events),
                      next_signals=len(report.transfers), january_values=prefix["january_valuations"],
                      event_only_days=len(blocked), carry_cases=len(carry), rejection_cases=len(rejected),
                      source_event_stop=sum(row["event_status"] == "STOP" for row in source), source_price_unknown=len(source))
    except (ValueError, KeyError, TypeError, OSError, AssertionError, csv.Error) as error:
        issue = getattr(error, "issue", None) or dict(status="STOP", action="verification",
                    reason=error.strerror if isinstance(error, OSError) else str(error))
        notices.append(dict(issue, case="verification"))
    emit(out/"days.csv", DAILY, report.daily if report else [])
    emit(out/"event_only.csv", EVENT_ONLY, blocked)
    emit(out/"carry.csv", CARRY, carry)
    emit(out/"refusals.csv", REFUSALS, rejected)
    emit(out/"issues.csv", ISSUES, [*(report.issues if report else []), *notices])
    emit(out/"source_status.csv", SOURCE, source)
    json_file(out/"prefix.json", prefix)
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
