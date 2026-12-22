"""Авторская сверка на закрепленном префиксе и переданных исходах R27"""

from collections import defaultdict
from dataclasses import dataclass, field
from hashlib import sha256
import json
from pathlib import Path

from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger
from research.hq_reviews.r27.results.sol_2 import inputs, window as r27
from research.hq_reviews.r27.results.terra_a import bridge

from .assembly import (
    EVENT_FIELDS, EVENT_KEY, TERM_FIELDS, EventDay, NextSignal, assemble_window, inventory_bytes,
)


BASE = inputs.HQ / "r28"
ASSIGNMENT = "787b14767795d9ad9b0aa9bf1c99e556a0f1867c"
A = inputs.HQ / "r27/results/terra_a"
B = inputs.HQ / "r27/results/terra_b/output"
LEDGER_OUTPUT = inputs.HQ / "r27/results/sol_2/output"
FORECASTS = inputs.HQ / "r26/results/astra/output/intake.csv"
SESSIONS = inputs.R25 / "inputs/sessions.csv"
PRICES = inputs.R25 / "results/terra_a/closes.csv"
SETTLEMENTS = inputs.R25 / "results/terra_b/final/settlements.csv"
FIELDS = (
    "case", "kind", "model", "mode", "signal", "execution", "boundary", "through", "daily_rows", "orders",
    "status", "blocked_keys", "last_valuation", "nav_usd", "cash_usd", "pending_usd", "rights_usd",
    "equity_usd", "positions_next", "fe_shares_next", "open_rights", "queued_sales", "initial_snapshot_sha256",
    "snapshot_sha256", "inventory_sha256", "binding_sha256", "certificate_status",
)
ISSUE_FIELDS = ("scope", "source", "status", "source_status", "action", "model", "signal", "execution", "date",
                "security_id", "type", "origin", "reason")
INVENTORY_FIELDS = ("model", "signal", "security_id", "held_shares", "positions", "nav_usd",
                    "expected_sha256", "inventory_sha256", "status", "certificate_status")


def require(ok, action, reason, **key):
    ledger.require(ok, action, reason, **key)


def spec():
    data = json.loads(Path(__file__).with_name("input_pins.json").read_bytes())
    require(data["assignment_commit"] == ASSIGNMENT and data["role"] == "sol_2", "input_gate", "assignment_pin")
    return data


def pinned_bytes(root, path, pins):
    raw = (root / path).read_bytes()
    require(sha256(raw).hexdigest() == pins[str(path)], "input_gate", "source_hash_mismatch", source=str(path))
    return raw


def forecasts(root, common):
    rows = inputs.table(root, FORECASTS)
    result = {(row["model"], row["signal"]): row["forecast_sha256"] for row in rows}
    require(len(rows) == len(result) == 36 and result.keys() ==
            {(m,s) for m in inputs.BOOKS for s in common.windows} and all(
                r["forecast_status"] == "PASS" and
                r["execution"] == common.windows[r["signal"]]["execution"] for r in rows),
            "forecast", "forecast_hash_keys")
    return result


def next_input(common, hashes, book, signal):
    return NextSignal(common.signal_data(signal), hashes[book, signal])


def record(label, kind, w, result, start_sha, order_count, through):
    daily = result.last_valuation
    nxt = result.handoff.decision if result.handoff else None
    fe = next((r["held_shares"] for r in nxt.holdings if r["security_id"] == inputs.FE), "") if nxt else ""
    cap = result.checkpoint
    return dict(zip(FIELDS, (
        label, kind, w.model, w.mode, w.signal, w.execution, w.boundary, through, len(result.daily), order_count,
        result.status, len(result.issues), daily.date if daily else "", daily.nav if daily else "",
        daily.settled if daily else "", daily.unsettled if daily else "", daily.rights if daily else "",
        daily.equity if daily else "", len(nxt.holdings) if nxt else "", fe, len(cap["rights"]) if cap else "",
        len(cap["queue"]) if cap else "", start_sha, result.checkpoint_sha256 or "",
        result.handoff.inventory_sha256 if result.handoff else "",
        result.handoff.binding_sha256 if result.handoff else "", "NOT_RUN",
    )))


def archive_phase(root, common_pins, phase_pins, phase, signal, end):
    home = inputs.ARCHIVE / phase
    manifest, orders = (pinned_bytes(root, home / f"{n}.csv", phase_pins) for n in ("packets","orders"))
    sealed = bridge.prepare(root, orders, phase_pins[str(home/"orders.csv")],
                            manifest, phase_pins[str(home/"packets.csv")])
    fill_file = A / ("output/prefix_fills.csv" if phase == "prefix" else "output/fills.csv")
    fills = r27.csv_rows(pinned_bytes(root, fill_file, phase_pins), r27.FILL_FIELDS)
    selected = [r for r in fills if r["signal"] == signal]
    require(len(selected) == (30 if phase == "prefix" else 34), "pilot", "fill_count", signal=signal)
    quote = bridge.open_window(sealed, signal, pinned_bytes(root, SESSIONS, common_pins), common_pins[str(SESSIONS)],
                               pinned_bytes(root, PRICES, common_pins), common_pins[str(PRICES)]).quote
    tape = inputs.PilotTape(sealed.packets, sealed.orders, tuple(selected), {})
    efile, tfile = (B / f"archive_{phase}_{s}.csv" for s in ("events","event_terms"))
    events = r27.csv_rows(pinned_bytes(root, efile, phase_pins), EVENT_FIELDS)
    terms = r27.csv_rows(pinned_bytes(root, tfile, phase_pins), TERM_FIELDS)
    keys = [{tuple(r[k] for k in EVENT_KEY) for r in values} for values in (events, terms)]
    require(len(events) == len(terms) == len(keys[0]) and keys[0] == keys[1], "pilot", "event_term_keys", signal=signal)
    daily, day_terms = defaultdict(list), defaultdict(list)
    for r in events:
        if signal < r["date"] <= end:
            daily[r["model"], r["date"]].append(r)
    for r in terms:
        if signal < r["date"] <= end:
            day_terms[r["model"], r["date"]].append(r)
    require(sum(map(len, daily.values())) == (21 if phase == "prefix" else 3), "pilot", "event_count", signal=signal)
    anchored = {
        m: r27.encode_csv(TERM_FIELDS, [r for r in terms if r["model"] == m and r["type"] == ledger.ENTITLEMENT])
        for m in inputs.BOOKS
    }

    def source(book, date):
        key = book, date
        return EventDay(book, signal, date, tuple(daily[key]), tuple(day_terms[key]), (), True)

    return tape, anchored, quote, source, len(selected)


@dataclass
class Proof:
    rows: list = field(default_factory=list)
    daily: list = field(default_factory=list)
    states: list = field(default_factory=list)
    prefix_rows: int = 0
    positions: int = 0
    fills: int = 0
    transfers: int = 0


def compare_account_rows(root, objects, source):
    accounts = [x.state for x in objects]
    positions = [r for x in objects for r in x.holdings]
    inputs.compare(accounts, inputs.table(root, source/"state.csv"),
                   ("model","signal"), ledger.STATE_FIELDS[2:], "signal_state")
    inputs.compare(positions, inputs.table(root, source/"holdings.csv"),
                   ("model","signal","security_id"), ledger.HOLDING_FIELDS[3:], "signal_positions")
    return accounts, positions


def pilot(root, pins, common_pins, common, hashes, proof):
    entries = pins["files"]
    prefix_pins = inputs.verified_group(root, entries["prefix"])
    tape, anchored, quote, event_source, first_fills = archive_phase(
        root, common_pins, prefix_pins, "prefix", inputs.START, inputs.JAN
    )
    expect = {(r["mode"], r["model"]):r for r in pins["prefix_snapshots"]}
    carried, mode_values, mode_decisions = {}, {}, {}
    for mode in ledger.MODES:
        values, decisions = [], []
        for book in inputs.BOOKS:
            w = common.window(inputs.START, book, mode)
            opening = ledger.initial(book, inputs.START, mode, "100000", {})
            snap = ledger.snapshot(opening)
            start_hash = expect[mode, book]["from_sha256"]
            first = ledger.measure(opening, {})
            decisions.append(r27.decision_input(opening, first, common.signal_data(inputs.START)))
            files = tape.packet(w)
            result = assemble_window(
                w, common.sessions, snap, files, inputs.trusted(start_hash, files),
                quote=quote, event_day=lambda d, book=book: event_source(book,d), origin_tape=anchored[book],
                origin_sha256=sha256(anchored[book]).hexdigest(), next_signal=next_input(common, hashes, book, inputs.JAN),
            )
            require(result.status == "PASS" and result.handoff is not None and
                    result.checkpoint_sha256 == expect[mode, book]["snapshot_sha256"] ==
                    result.handoff.snapshot_sha256, "pilot", "prefix_snapshot_or_handoff", **w.key)
            if book == "H":
                hold = {r["security_id"]: int(r["held_shares"]) for r in result.handoff.decision.holdings}
                require(hold.get(inputs.FE) == 148, "pilot", "own_january_fe", **w.key)
            count = len(r27.csv_rows(files.orders, r27.packets.FIELDS))
            proof.rows.append(record("archive_prefix","archive",w,result,start_hash,count,inputs.JAN))
            values.extend([first, *result.daily])
            decisions.append(result.handoff.decision)
            carried[mode, book] = result
        mode_values[mode], mode_decisions[mode] = values, decisions

    inputs.verified_group(root, entries["prefix_controls"])
    for mode in ledger.MODES:
        values = [d.row() for d in mode_values[mode]]
        inputs.compare(values, inputs.table(root, inputs.ARCHIVE/"prefix/expected_daily.csv"),
                       ("book","date"), ledger.DAILY_FIELDS[2:], "prefix_daily")
        accounts, positions = compare_account_rows(root, mode_decisions[mode], inputs.ARCHIVE/"prefix")
        rights = [r for m in inputs.BOOKS for r in inputs.rights_rows(carried[mode,m].checkpoint)]
        inputs.compare(rights, inputs.table(root, inputs.ARCHIVE/"prefix/open_rights.csv"),
                       inputs.RIGHT_FIELDS[:3], ("amount_usd",), "prefix_rights")
        require((len(values), len(accounts), len(positions), len(rights)) == (66,6,106,9),
                "pilot", "prefix_coverage")
    proof.prefix_rows, proof.positions = 66, 106
    proof.daily = [d.row() for d in mode_values[ledger.ON]]
    proof.states = [r.state for r in mode_decisions[ledger.ON]]

    # Только после сверки префикса открыть февральские исходы и контроль
    full_pins = inputs.verified_group(root, entries["continuation"])
    tape, full_anchors, quote, event_source, second_fills = archive_phase(
        root, common_pins, full_pins, "full", inputs.JAN, inputs.FEB
    )
    require(full_anchors == anchored, "pilot", "origin_terms_changed_between_phases")
    ended = {}
    for mode in ledger.MODES:
        for book in inputs.BOOKS:
            w = common.window(inputs.JAN, book, mode)
            previous = carried[mode, book]
            snap = json.loads(json.dumps(previous.checkpoint))
            files = tape.packet(w)
            starting = previous.handoff.snapshot_sha256
            result = assemble_window(
                w, common.sessions, snap, files, inputs.trusted(starting, files), through=inputs.FEB,
                quote=quote, event_day=lambda d, book=book: event_source(book,d), origin_tape=anchored[book],
                origin_sha256=sha256(anchored[book]).hexdigest(),
            )
            require(result.status == "PASS" and result.handoff is None and len(result.daily) == 1,
                    "pilot", "continuation", **w.key)
            count = len(r27.csv_rows(files.orders, r27.packets.FIELDS))
            proof.rows.append(record("archive_continuation","archive",w,result,starting,count,inputs.FEB))
            mode_values[mode].extend(result.daily)
            ended[mode,book] = result
            proof.transfers += 1
    inputs.verified_group(root, entries["full_controls"])
    checkpoint_control = {(r["mode"],r["model"],r["signal"]):r for r in inputs.table(root, BASE/"inputs/links.csv")}
    for mode in ledger.MODES:
        values = [d.row() for d in mode_values[mode]]
        for plan in (inputs.ARCHIVE/"full/expected_daily.csv", LEDGER_OUTPUT/"daily.csv"):
            inputs.compare(values, inputs.table(root, plan), ("book","date"), ledger.DAILY_FIELDS[2:], "full_daily")
        states, _ = compare_account_rows(root, mode_decisions[mode], inputs.ARCHIVE/"full")
        inputs.compare(states, inputs.table(root, LEDGER_OUTPUT/"state.csv"), ("model","signal"),
                       ledger.STATE_FIELDS[2:], "R27_state")
        rights = [r for m in inputs.BOOKS for r in inputs.rights_rows(ended[mode,m].checkpoint)]
        inputs.compare(rights, inputs.table(root, inputs.ARCHIVE/"full/open_rights.csv"),
                       inputs.RIGHT_FIELDS[:3], ("amount_usd",), "full_rights")
        require(len(values) == 69 and len(rights) == 6 and
                sum(len(ended[mode,m].checkpoint["queue"]) for m in inputs.BOOKS) == 14, "pilot", "full_coverage")
        for book in inputs.BOOKS:
            control = checkpoint_control[mode,book,inputs.JAN]
            require(control["from_sha256"] == carried[mode,book].checkpoint_sha256 and
                    control["snapshot_sha256"] == ended[mode,book].checkpoint_sha256,
                    "pilot", "february_snapshot_hash", model=book, signal=inputs.JAN)
    require(mode_values[ledger.ON] == mode_values[ledger.AFTER], "pilot", "differing_historical_modes")
    proof.daily = sorted((d.row() for d in mode_values[ledger.ON]), key=lambda r:(r["book"],r["date"]))
    proof.fills = first_fills + second_fills


def inventory_fixtures(root, common, hashes):
    results = []
    for row in inputs.table(root, BASE/"inputs/fixtures.csv"):
        key = model, signal = row["model"], row["signal"]
        sid, q = row["security_id"], int(row["held_shares"])
        require(row["complete"] == "1" and row["scope"] == "SYNTHETIC_ISOLATED" and sid == inputs.FE and q == 7,
                "fixture", "unexpected_fixture", model=model, signal=signal)
        state = ledger.initial(model, signal, ledger.ON, row["settled_usd"], {sid:q})
        mark = next(m["mark_usd"] for m in common.marks[signal] if m["security_id"] == sid)
        valued = ledger.measure(state, {sid:ledger.money(mark)})
        require(str(valued.unsettled) == row["unsettled_usd"] and str(valued.rights) == row["rights_usd"] and
                valued.nav == ledger.money(row["nav_usd"]), "fixture", "fixture_nav", model=model, signal=signal)
        decision = r27.decision_input(state, valued, common.signal_data(signal))
        bytes_ = inventory_bytes(decision, hashes[key])
        digest = sha256(bytes_).hexdigest()
        require(digest == row["inventory_sha256"], "fixture", "inventory_sha256", model=model, signal=signal)
        results.append(dict(zip(INVENTORY_FIELDS, (model,signal,sid,q,len(decision.holdings),valued.nav,
                                                   row["inventory_sha256"],digest,"PASS","NOT_RUN"))))
    require(len(results) == 30 and len({(r["model"],r["signal"]) for r in results}) == 30,
            "fixture", "inventory_fixture_coverage")
    return results
