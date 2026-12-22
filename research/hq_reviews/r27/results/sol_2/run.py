"""Проверка модуля окна на сохраненном R25 и искусственных состояниях"""

import argparse
from collections import Counter
import csv
from dataclasses import dataclass, field
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger
from research.hq_reviews.r27.results.sol_2.checks import CASE_FIELDS, artificial_checks, evidence, expect
from research.hq_reviews.r27.results.sol_2.inputs import (
    ARCHIVE, BASE, BOOKS, FEB, FE, JAN, R26_LEDGER, RIGHT_FIELDS, START,
    compare, grid, lock, pilot_tape, require, rights_rows, table, trusted, verified_group,
)
from research.hq_reviews.r27.results.sol_2.window import decision_input, encode_csv, execute_window


ISSUE_FIELDS = ("scope", "status", "source", "action", "model", "signal", "execution", "date", "security_id",
                "origin", "price_status", "event_status", "reason")
ERRORS = (ValueError, KeyError, TypeError, OSError, csv.Error, AssertionError)


@dataclass
class Proof:
    cases: list = field(default_factory=list)
    daily: list = field(default_factory=list)
    states: list = field(default_factory=list)
    prefix_rows: int = 0
    holdings_count: int = 0
    prefix_rights_count: int = 0
    final_rights_count: int = 0
    queued_sales: int = 0
    fills: int = 0
    handoff_checks: int = 0
    archive_equal: bool = False


def failure(scope, exc):
    if isinstance(exc, ledger.LedgerError):
        return dict(scope=scope, **exc.issue)
    return dict(scope=scope, status="STOP", action="verification", reason=str(exc) or type(exc).__name__)


def generate_issues(conditions):
    require(len(conditions) == len({(r["signal"], r["date"], r["security_id"]) for r in conditions}) == 43,
            "source_status", "price_gap_keys")
    return [dict(scope="annual_data", status=r["source_action"], source="inputs/conditions.csv",
                 action="position_dependent_price_or_right", signal=r["signal"], date=r["date"],
                 security_id=r["security_id"], price_status=r["price"], event_status=r["event"], reason=r["cause"])
            for r in conditions]


def checkpoint_controls(root):
    return {(r["phase"], r["mode"], r["model"], r["date"]): r
            for r in table(root, R26_LEDGER / "checkpoints.csv")}


def check_sha(control, stage, point, mode, book, day):
    require(point["sha256"] == control[stage, mode, book, day]["snapshot_sha256"],
            "pilot_compare", "r26_checkpoint_hash", model=book, date=day)


def check_rights(root, snapshots, stage):
    fact = [row for snap in snapshots for row in rights_rows(snap)]
    wanted = table(root, ARCHIVE / stage / "open_rights.csv")
    compare(fact, wanted, RIGHT_FIELDS[:3], ("amount_usd",), stage + "_open_rights")
    return len(fact)


def pilot(root, spec, common, proof):
    pins = spec["files"]
    verified_group(root, pins["prefix"])
    verified_group(root, pins["prefix_controls"])
    prefix = pilot_tape(root, common, START, JAN, "prefix")
    controls = {(r["phase"], r["mode"], r["model"], r["date"]): r for r in spec["prefix_checkpoints"]}

    # Снимки 31.01 получены до открытия полной папки и среза котировок 03.02
    carried, mode_daily, mode_states = {}, {}, {}
    for mode in ledger.MODES:
        interim, signal_objects = [], []
        for book in BOOKS:
            w = common.window(START, book, mode)
            state = ledger.initial(book, START, mode, "100000", {})
            snap = ledger.snapshot(state)
            opened = ledger.measure(state, {})
            signal_objects.append(decision_input(state, opened, common.signal_data(START)))
            files = prefix.packet(w)
            before = controls["prefix", mode, book, START]["snapshot_sha256"]
            result = execute_window(w, common.sessions, snap, files, trusted(before, files), prefix.feed(book),
                                    next_signal=common.signal_data(JAN))
            require(not result.issues and result.next_decision is not None, "pilot", "missing_january_input", **w.key)
            check_sha(controls, "prefix", result.checkpoint, mode, book, JAN)
            carried[mode, book] = result
            signal_objects.append(result.next_decision)
            interim.extend([opened, *result.daily])
            proof.cases.append(evidence("archived_january", "archive", w, result, before))
            if book == "H":
                holdings = {r["security_id"]: int(r["held_shares"]) for r in result.next_decision.holdings}
                require(holdings.get(FE) == 148, "pilot_compare", "own_fe_on_january_signal",
                        model=book, signal=JAN, security_id=FE)
        daily = [d.row() for d in interim]
        accounts = [x.state for x in signal_objects]
        lots = [lot for x in signal_objects for lot in x.holdings]
        compare(daily, table(root, ARCHIVE / "prefix/expected_daily.csv"),
                ("book", "date"), ledger.DAILY_FIELDS[2:], "prefix_daily")
        compare(accounts, table(root, ARCHIVE / "prefix/state.csv"),
                ("model", "signal"), ledger.STATE_FIELDS[2:], "prefix_state")
        compare(lots, table(root, ARCHIVE / "prefix/holdings.csv"),
                ("model", "signal", "security_id"), ledger.HOLDING_FIELDS[3:], "prefix_holdings")
        snapshots = [carried[mode, book].checkpoint for book in BOOKS]
        count = check_rights(root, snapshots, "prefix")
        planned = [{**r, "signal": JAN} for snap in snapshots for r in rights_rows(snap)]
        compare(planned, table(root, ARCHIVE / "prefix/planned_open_rights.csv"),
                ("model", "signal", "security_id", "origin"), ("amount_usd",), "prefix_rights_at_signal")
        require((len(daily), len(accounts), len(lots), count) == (66, 6, 106, 9), "pilot", "prefix_coverage")
        mode_daily[mode], mode_states[mode] = interim, accounts
    proof.prefix_rows = 66
    proof.holdings_count = 106
    proof.prefix_rights_count = 9
    proof.daily = [d.row() for d in mode_daily[ledger.ON]]
    proof.states = mode_states[ledger.ON]

    verified_group(root, pins["continuation"])
    continuation = pilot_tape(root, common, JAN, FEB, "full")
    verified_group(root, pins["full_controls"])
    controls = checkpoint_controls(root)
    final_daily = {}
    for mode in ledger.MODES:
        result_rows, closes = mode_daily[mode].copy(), []
        for book in BOOKS:
            w = common.window(JAN, book, mode)
            prior = carried[mode, book]
            start_digest = prior.checkpoint_sha256
            snap = json.loads(json.dumps(prior.checkpoint))
            files = continuation.packet(w)
            pins_for_window = trusted(start_digest, files)
            feed = continuation.feed(book)
            if book == "H":
                original = snap["positions"]
                changed = [[sid, q + 1 if sid == FE else q] for sid, q in original]
                tampered = {k: v for k, v in snap.items() if k != "sha256"}
                tampered["positions"] = changed
                tampered["sha256"] = ledger.payload_hash(tampered)
                refusal = expect("STOP", "snapshot_hash_mismatch", execute_window, w, common.sessions, tampered,
                                 files, pins_for_window, feed, through=FEB)
                proof.cases.append(evidence("wrong_january_fe_at_old_hash", "mutation", w, None, start_digest, refusal))
            result = execute_window(w, common.sessions, snap, files, pins_for_window, feed, through=FEB)
            require(not result.issues and len(result.daily) == 1 and result.next_decision is None,
                    "pilot", "bad_february_prefix", **w.key)
            check_sha(controls, "full", result.checkpoint, mode, book, FEB)
            proof.cases.append(evidence("archived_continuation", "archive", w, result, start_digest))
            result_rows.extend(result.daily)
            closes.append(result.checkpoint)
            proof.handoff_checks += 1
        rights = check_rights(root, closes, "full")
        queue = sum(len(point["queue"]) for point in closes)
        require((len(result_rows), rights, queue) == (69, 6, 14), "pilot", "full_coverage")
        want_release = "2020-02-05" if mode == ledger.ON else "2020-02-06"
        require(all((s["execution"], s["due"], s["release"]) == (FEB, "2020-02-05", want_release)
                    for point in closes for s in point["queue"]), "pilot_compare", "sale_queue_dates", date=FEB)
        end_rows = [d.row() for d in result_rows]
        for path in (ARCHIVE / "full/expected_daily.csv", R26_LEDGER / "daily.csv"):
            compare(end_rows, table(root, path), ("book", "date"), ledger.DAILY_FIELDS[2:], "full_daily")
        compare(mode_states[mode], table(root, ARCHIVE / "full/state.csv"), ("model", "signal"),
                ledger.STATE_FIELDS[2:], "archived_state")
        final_daily[mode] = sorted(end_rows, key=lambda row: (row["book"], row["date"]))
    require(final_daily[ledger.ON] == final_daily[ledger.AFTER] and
            mode_states[ledger.ON] == mode_states[ledger.AFTER], "pilot_compare", "historical_modes")
    proof.daily = final_daily[ledger.ON]
    proof.archive_equal = True
    proof.final_rights_count = 6
    proof.queued_sales = 14
    proof.fills = len(continuation.fills)


def write(path, fields, records):
    cleaned = ({k: ledger.text(v) for k, v in row.items()} for row in records)
    path.write_bytes(encode_csv(fields, cleaned))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True)
    root, spec, proof = args.root, lock(), Proof()
    pins = spec["files"]
    issues, artificial, window_count = [], [], 0
    try:
        verified_group(root, pins["common"])
        common = grid(root)
        window_count = len(common.windows)
        conditions = table(root, BASE / "inputs/conditions.csv")
        issues.extend(generate_issues(conditions))
    except ERRORS as exc:
        issues.append(failure("common", exc))
    else:
        try:
            pilot(root, spec, common, proof)
        except ERRORS as exc:
            issues.append(failure("pilot", exc))
        try:
            artificial = artificial_checks(common, conditions)
        except ERRORS as exc:
            issues.append(failure("synthetic", exc))

    technical = [r for r in issues if r["scope"] != "annual_data"]
    status = "STOP" if any(r["status"] == "STOP" for r in technical) else (
        "PASS" if proof.archive_equal and len(artificial) == 38 and not technical else "UNKNOWN")
    summary = dict(
        status=status, annual_inputs="UNKNOWN", actual_cash_mode="UNKNOWN", windows_verified=window_count,
        pilot_daily_rows=len(proof.daily), prefix_rows_per_mode=proof.prefix_rows,
        signal_states=len(proof.states), signal_positions=proof.holdings_count, fills=proof.fills,
        prefix_open_rights=proof.prefix_rights_count, final_open_rights=proof.final_rights_count,
        sale_queue_per_mode=proof.queued_sales, restored_continuations=proof.handoff_checks,
        artificial_rows=len(artificial), source_statuses=dict(Counter(
            r["status"] for r in issues if r["scope"] == "annual_data")),
        modes=list(ledger.MODES),
    )
    for name, fields, values in (
        ("windows", CASE_FIELDS, [*proof.cases, *artificial]), ("daily", ledger.DAILY_FIELDS, proof.daily),
        ("state", ledger.STATE_FIELDS, proof.states), ("issues", ISSUE_FIELDS, issues),
    ):
        write(args.output / (name + ".csv"), fields, values)
    (args.output / "status.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(summary, sort_keys=True))
    return int(status != "PASS")


if __name__ == "__main__":
    sys.exit(main())
