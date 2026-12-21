"""Авторская сверка модуля расчетов R26 / Sol 2"""

import argparse
from collections import Counter
import csv
from fractions import Fraction
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from month_ledger import DAILY_FIELDS, MODES, LedgerError, require, restore
from pilot_adapter import (
    BASE, BOOKS, JAN, PILOT_END, XNYS, calendar_from, compare, lock, read_feed, roll, table, verified, write,
)
from probes import SYNTHETIC_FIELDS, signature, synthetic


CHECK_FIELDS = (
    "phase", "mode", "model", "date", "cash_usd", "pending_usd", "rights_usd", "equity_usd", "nav_usd",
    "queued_sales", "open_rights", "paid_rights", "first_queued_open", "snapshot_sha256",
)
ISSUE_FIELDS = ("scope", "status", "source", "mode", "action", "model", "signal", "date",
                "security_id", "origin", "reason")
DATA_ERRORS = (ValueError, KeyError, TypeError, OSError, csv.Error, AssertionError)


def issue(log, scope, exc):
    if isinstance(exc, LedgerError):
        log.append({"scope": scope, **exc.issue})
    else:
        log.append({"scope": scope, "status": "STOP", "action": "verification",
                    "reason": str(exc) or type(exc).__name__})


def phase(root, name, calendar, pins, log):
    proofs = {}
    verified(root, pins[name + "_input"])
    feed = read_feed(root, name)
    for mode in MODES:
        for book in BOOKS:
            try:
                proofs[mode, book] = roll(feed, calendar, mode, book)
                for fault in proofs[mode, book][6]:
                    log.append({"scope": name, "mode": mode, **fault})
            except DATA_ERRORS as exc:
                issue(log, name, exc)
    verified(root, pins[name + "_control"])
    for mode in MODES:
        if all((mode, book) in proofs for book in BOOKS):
            compare(root, name, [proofs[mode, book] for book in BOOKS])
    return feed, proofs


def report_checkpoint(label, mode, book, result, calendar):
    scale = {d.date: d for d in result[0]}
    for when, raw in sorted(result[4].items()):
        obs = scale[when]
        snap = restore(raw, calendar, expected_sha256=raw["sha256"])
        known = [s.release for s in snap.queue if s.release]
        yield dict(zip(CHECK_FIELDS, (label, mode, book, when, obs.settled, obs.unsettled, obs.rights,
                                      obs.equity, obs.nav, len(snap.queue), len(snap.rights), len(snap.paid_rights),
                                      min(known) if known else "", signature(snap))))


def reconcile(full_feed, proper, partial, calendar):
    prefix_matched, resumed = 0, 0
    for mode in MODES:
        for book in BOOKS:
            old, new = partial[mode, book], proper[mode, book]
            require(old[0] == [d for d in new[0] if d.date <= JAN] and old[1:4] == new[1:4] and
                    old[4][JAN] == new[4][JAN], "pilot_compare", "prefix_changed", date=JAN, model=book)
            prefix_matched += len(old[0])
            snap = old[4][JAN]
            continued = roll(full_feed, calendar, mode, book,
                             restore(snap, calendar, expected_sha256=snap["sha256"]))
            require(continued[0] == [d for d in new[0] if d.date > JAN] and continued[5] == new[5],
                    "pilot_compare", "saved_state_changed_continuation", date=PILOT_END, model=book)
            resumed += 1
    return prefix_matched, resumed


def common_rows(proper):
    first, second = ({(r.model, r.date): r for book in BOOKS for r in proper[mode, book][0]}
                     for mode in MODES)
    require(first == second and len(first) == 69, "pilot_compare", "archive_not_invariant_to_release_mode")
    return [first[k].row() for k in sorted(first)]


def source_issues(root, calendar, log):
    gaps = table(root / BASE / "inputs/gaps.csv")
    require(len(gaps) == 43, "annual_data", "gap_key_count")
    for row in gaps:
        status = row["event_status"]
        log.append({
            "scope": "annual_data", "status": status if status in ("STOP", "UNKNOWN") else "UNKNOWN",
            "source": "inputs/gaps.csv", "signal": row["signal"], "date": row["date"],
            "security_id": row["security_id"], "reason": row["reason"], "action": "position_dependent_price_or_right",
        })
    for day, rule in sorted(calendar.by_sale.items()):
        for mode in MODES:
            if rule.opening(mode) is None:
                log.append({"scope": "annual_data", "status": "UNKNOWN", "source": "settlements.csv", "mode": mode,
                            "date": day, "action": "cash_release",
                            "reason": "no_settlement_in_window" if rule.due is None else "no_later_open_in_window"})
    return len(gaps)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True)
    root, pins, log = args.root, lock(), []
    daily, checkpoints, artificial = [], [], []
    gaps = archive = january = transitions = full_count = sales = 0
    bounds = {"prefix": 0, "full": 0}
    calendar = None
    try:
        verified(root, pins["common"])
        calendar = calendar_from(root)
        gaps = source_issues(root, calendar, log)
    except DATA_ERRORS as exc:
        issue(log, "common", exc)
    if calendar is not None:
        try:
            oct12 = next(r for r in table(root / XNYS) if r["date"] == "2020-10-12")
            require((oct12["xnys_trading_session"], oct12["candidate_standard_equity_settlement_day"]) == ("1", "0"),
                    "synthetic_calendar", "october_nonsettlement_open")
            artificial = synthetic(calendar)
        except (StopIteration, *DATA_ERRORS) as exc:
            issue(log, "synthetic", exc)
        prefix = full = {}
        # До окончания префикса полная папка пилота и февральский Close не открываются
        for name in ("prefix", "full"):
            try:
                feed, proofs = phase(root, name, calendar, pins, log)
                bounds[name] = len(proofs)
                if name == "prefix":
                    prefix = proofs
                else:
                    full_feed, full = feed, proofs
                for (mode, book), proof in sorted(proofs.items()):
                    checkpoints.extend(report_checkpoint(name, mode, book, proof, calendar))
            except DATA_ERRORS as exc:
                issue(log, name, exc)
        if bounds["full"] == 6:
            try:
                daily = common_rows(full)
                archive = len(daily)
                full_count = full_feed.order_count
                ending = [full[mode, m][5] for mode in MODES for m in BOOKS]
                require(all(s.due == "2020-02-05" and s.release is not None for account in ending for s in account.queue),
                        "pilot_compare", "unproved_archived_sale_schedule", date=PILOT_END)
                require(sum(len(book.queue) for book in ending) == 28 and
                        sum(len(book.rights) for book in ending) == 12,
                        "pilot_compare", "archived_queue_or_right_count", date=PILOT_END)
                sales = 14
                if bounds["prefix"] == 6:
                    january, transitions = reconcile(full_feed, full, prefix, calendar)
                    require(january == 132 and transitions == 6, "pilot_compare", "monthly_coverage")
            except DATA_ERRORS as exc:
                issue(log, "bridge", exc)
    technical = [r for r in log if r["scope"] != "annual_data"]
    coverage_ok = archive == 69 and january == 132 and transitions == 6 and len(artificial) == 38
    status = "STOP" if any(r["status"] == "STOP" for r in technical) else "PASS" if not technical and coverage_ok else "UNKNOWN"
    summary = {
        "status": status, "annual_inputs_status": "UNKNOWN", "source_statuses": dict(Counter(
            r["status"] for r in log if r["scope"] == "annual_data")),
        "retained_price_gaps": gaps, "pilot_daily_rows": archive,
        "prefix_equal_per_mode": january // 2, "resume_checks": transitions, "archive_fills": full_count,
        "sale_queue_rows_per_mode": sales, "archive_tracks": bounds, "synthetic_rows": len(artificial),
        "synthetic_outcomes": dict(Counter(r["status"] for r in artificial)), "modes": list(MODES),
    }
    for name, fields, values in (("daily", DAILY_FIELDS, daily), ("checkpoints", CHECK_FIELDS, checkpoints),
                                ("synthetic", SYNTHETIC_FIELDS, artificial), ("issues", ISSUE_FIELDS, log)):
        write(args.output / (name + ".csv"), fields, values)
    (args.output / "status.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(summary, sort_keys=True))
    return int(status != "PASS")


if __name__ == "__main__":
    sys.exit(main())
