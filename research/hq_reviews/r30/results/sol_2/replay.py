"""Проверка двух сигналов на архивных подачах и исходах R25-R29"""

from dataclasses import dataclass, field
import json

from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger
from research.hq_reviews.r27.results.sol_2 import inputs, window as r27
from research.hq_reviews.r28.results.sol_2 import assembly
from research.hq_reviews.r29.results.terra_a import access

from . import pinned
from .bridge import ExecutionPin, seal_pair
from .pinned import decode, digest
from .sample_step import archive_step


MARKET = pinned.R29 / "results/terra_a"
EVENTS = pinned.R28 / "results/terra_b/output"
PHASES = (("prefix", inputs.START, inputs.JAN), ("full", inputs.JAN, inputs.FEB))
MODELS = "HBM"


def require(ok, reason, **key):
    ledger.require(ok, "verification", reason, **key)


def market_reader(bridge, path):
    pins = bridge.pins
    prices = access.prices.build(bridge.root, path, trusted_marks_sha256=pins.sha(access.prices.MARKS_PATH),
                                 trusted_closes_sha256=pins.sha(access.prices.CLOSES_PATH))
    commits = pinned.index(pins.table(MARKET/"output/dataset_receipts.csv"), "path")
    receipt = commits[path,]
    require((digest(prices.marks_bytes), digest(prices.closes_bytes)) ==
            (receipt["marks_sha256"], receipt["closes_sha256"]), "market_input_control", path=path)
    paths = (pinned.R29/"inputs/slots.csv", pinned.R25/"inputs/sessions.csv", pinned.R27/"inputs/conditions.csv")
    evidence = [value for path in paths for value in (pins.read(path), pins.sha(path))]
    return access.Access(bridge.root, prices, receipt["commitment_sha256"], *evidence)


class ArchivePhase:
    def __init__(self, bridge, phase, signal, end):
        self.pins = bridge.pins
        self.phase, self.signal, self.end = phase, signal, end
        self.archive = inputs.ARCHIVE / phase
        fill_input = pinned.R27/"results/terra_a/output" / ("prefix_fills.csv" if phase == "prefix" else "fills.csv")
        self.packets = r27.csv_rows(self.pins.read(self.archive/"packets.csv"), r27.PACKET_FIELDS)
        self.orders = r27.csv_rows(self.pins.read(self.archive/"orders.csv"), r27.packets.FIELDS)
        fills = r27.csv_rows(self.pins.read(fill_input), r27.FILL_FIELDS)
        self.fills = [row for row in fills if row["signal"] == signal]
        require((len(fills), len(self.fills)) == ((30, 30) if phase == "prefix" else (64, 34)),
                "wrong_archive_outcomes")
        self.terms = r27.csv_rows(self.pins.read(EVENTS/f"archive_{phase}_event_terms.csv"), assembly.TERM_FIELDS)
        self.price_pins = pinned.index(self.pins.table(MARKET/"packet_pins.csv"), "path", "model", "signal")

    def package(self, slot, reader):
        model = slot["model"]

        def encoded(rows, fields):
            return r27.encode_csv(fields, [r for r in rows if (r["model"], r["signal"]) == (model, self.signal)])

        raw = r27.PacketFiles(encoded(self.packets, r27.PACKET_FIELDS), encoded(self.orders, r27.packets.FIELDS),
                              encoded(self.fills, r27.FILL_FIELDS))
        pin = self.price_pins[slot["path"], model, self.signal]
        # SHA исходов выведен только из уже закрепленного архива R27
        execution = ExecutionPin(slot["path"], slot["slot"], pin["orders_sha256"], pin["packets_sha256"],
                                 digest(raw.fills))
        prepared = reader.prepare(slot, raw.orders, execution.orders_sha256, raw.packets, execution.packets_sha256,
                                  pin["commitment_sha256"])
        return raw, execution, prepared

    def origins(self, model):
        return r27.encode_csv(assembly.TERM_FIELDS, [r for r in self.terms if r["model"] == model
                                                   and r["type"] == ledger.ENTITLEMENT and r["origin"] <= self.end])


@dataclass
class ArchiveReport:
    daily: list = field(default_factory=list)
    handoffs: list = field(default_factory=list)
    issues: list = field(default_factory=list)
    receipts: list = field(default_factory=list)
    values: list = field(default_factory=list)
    events: list = field(default_factory=list)
    terms: list = field(default_factory=list)
    outcomes: int = 0
    rejections: int = 0


def queue_at(bridge, pair, pin):
    return bridge.bundle.window.restore_checkpoint(bridge.bundle.catalog, pin.model, pair.queue, pin.queue_sha256)


def daily_receipt(slot, mode, value, before, after, snapshot_sha, *, document="", native="", count=0,
                  refused=0, events=0, rights=0, handoff="", status="PASS"):
    return dict(model=slot["model"], path=slot["path"], slot=slot["slot"], signal=slot["signal"],
                date=value.date, mode=mode, status=status, previous_date=before.date if before else "",
                account_before_sha256=before.account_sha256 if before else "",
                queue_before_sha256=before.queue_sha256 if before else "",
                account_sha256=after.account_sha256, queue_sha256=after.queue_sha256,
                snapshot_sha256=snapshot_sha, day_sha256=document, result_sha256=native,
                outcomes=count, rejections=refused, events=events, open_rights=rights, inventory_sha256=handoff,
                cash_model_usd=ledger.text(value.settled), pending_usd=ledger.text(value.unsettled),
                rights_usd=ledger.text(value.rights), equity_usd=ledger.text(value.equity), nav_usd=ledger.text(value.nav))


def archive(bridge, report):
    pins = bridge.pins
    reader = market_reader(bridge, "nominal")
    producer = archive_step(bridge.bundle)
    carried = {}
    for phase, signal, end in PHASES:
        tape = ArchivePhase(bridge, phase, signal, end)
        for model in MODELS:
            slot = bridge.signals["nominal", model, signal]
            if phase == "prefix":
                initial = ledger.initial(model, signal, bridge.mode, "100000", {})
                queue, _ = bridge.bundle.fixtures.fresh(bridge.bundle.catalog, model, signal, "ARCHIVE")
                pair, before, snapshot_sha = seal_pair(slot, initial, queue)
                value = ledger.measure(initial, {})
                report.daily.append(daily_receipt(slot, bridge.mode, value, None, before, snapshot_sha, status="OPENING"))
                report.values.append(value.row())
            else:
                pair, before = carried[model]
            files, proof, prepared = tape.package(slot, reader)
            origin_tape = tape.origins(model)
            days = [d for d in bridge.bundle.catalog.sessions[signal] if d <= end]
            for date in days:
                opened = reader.open_day(prepared, date)
                trade_input = (files, proof) if date == slot["execution"] else (None, None)
                result = bridge.advance_day(slot, date, pair, before, quote=lambda _, sid: opened.quote(sid),
                                            handle_day=producer, origin_tape=origin_tape,
                                            origin_sha256=digest(origin_tape), execution=trade_input[0],
                                            execution_pin=trade_input[1])
                report.issues.extend(result.issues)
                require(result.committed and result.status == "PASS", "archive_day_refused",
                        model=model, signal=signal, date=date)
                checkpoint = decode(result.snapshots.account)
                require(result.pin.date == date and (result.pin.account_sha256 != before.account_sha256 and
                        result.pin.queue_sha256 != before.queue_sha256), "both_snapshots_must_change",
                        model=model, signal=signal, date=date)
                count, refused = len(result.outcomes), sum(t.shares == 0 for t in result.outcomes)
                handoff = result.handoff
                report.daily.append(daily_receipt(slot, bridge.mode, result.valuation, before, result.pin,
                                    checkpoint["sha256"], document=result.day_sha256, native=result.result_sha256,
                                    count=count, refused=refused, events=len(result.events),
                                    rights=len(checkpoint["rights"]),
                                    handoff=handoff.previous["inventory_sha256"] if handoff else ""))
                report.values.append(result.valuation.row())
                report.events.extend(result.events)
                report.terms.extend(result.event_terms)
                report.outcomes += count
                report.rejections += refused
                if handoff:
                    check_handoff(bridge, slot, handoff, checkpoint)
                    report.handoffs.append(dict(path=slot["path"], model=model, signal=date, previous_slot=slot["slot"],
                                                **{k: handoff.previous[k] for k in ("snapshot_sha256", "inventory_sha256")},
                                                ledger_positions=len(handoff.decision.holdings)))
                pair, before = result.snapshots, result.pin
            carried[model] = pair, before
            report.receipts.append(report.daily[-1])

        verify_phase(bridge, report, tape, carried)
    require(len(report.daily) == 69 and report.outcomes == 64 and len(report.events) == 24 and len(report.handoffs) == 3,
            "archive_scope_mismatch")
    verify_controls(bridge, report)


def check_handoff(bridge, slot, handoff, checkpoint):
    next_slot = bridge.signals[slot["path"], slot["model"], checkpoint["as_of"]]
    decision_state = handoff.decision.state
    require(handoff.previous == dict(slot=slot, snapshot_sha256=checkpoint["sha256"], inventory_sha256=digest(handoff.inventory))
            and next_slot["previous_slot"] == slot["slot"] and decision_state["signal"] == checkpoint["as_of"] and
            json.loads(handoff.inventory)["hashes"]["forecast.json"] == next_slot["forecast_sha256"],
            "handoff_context_or_inventory")


def verify_phase(bridge, report, tape, carried):
    pins, phase = bridge.pins, tape.phase
    inputs.compare(report.values, pins.table(tape.archive/"expected_daily.csv"),
                   ("book", "date"), ledger.DAILY_FIELDS[2:], "daily_r25")
    events = r27.csv_rows(pins.read(EVENTS/f"archive_{phase}_events.csv"), assembly.EVENT_FIELDS)
    inputs.compare(report.events, events, assembly.EVENT_KEY, ("amount_usd",), "events_r28")
    inputs.compare(report.terms, tape.terms, (*assembly.EVENT_KEY, "planned"), ("per_share",), "terms_r28")
    opened = []
    for pair, pin in carried.values():
        queue = queue_at(bridge, pair, pin)
        opened.extend(bridge.bundle.catalog.ledger.open_rights(queue["ledger_state"], bridge.bundle.catalog.calendar))
    control = pins.table(EVENTS/f"archive_{phase}_open_rights.csv")
    inputs.compare(opened, control, (*inputs.RIGHT_FIELDS[:3], "scheduled_date"), ("amount_usd",), "open_rights_r28")


def verify_controls(bridge, report):
    pins = bridge.pins
    short = pinned.index(pins.table(pinned.R30/"inputs/short.csv"), "path", "model", "signal")
    transfers = pinned.index(pins.table(pinned.R29/"inputs/transfers.csv"), "model", "signal")
    g = pinned.index(report.daily, "model", "date")
    for receipt in report.handoffs:
        source = transfers[receipt["model"], receipt["signal"]]
        require(receipt["inventory_sha256"] == source["ledger_sha256"], "handoff_pre_binding_hash",
                model=receipt["model"], date=receipt["signal"])
        receipt["bound_reference_sha256"] = source["bound_sha256"]
    for out in report.receipts:
        control = short["nominal", out["model"], out["signal"]]
        days = [r for (model, day), r in g.items()
                if model == out["model"] and out["signal"] < day <= out["date"]]
        expected = tuple(int(control[k]) for k in ("outcomes", "events", "closes", "rights"))
        actual = sum(r["outcomes"] for r in days), sum(r["events"] for r in days), len(days), out["open_rights"]
        require((out["slot"], out["date"], out["snapshot_sha256"], ledger.money(out["nav_usd"])) ==
                (control["slot"], control["through"], control["snapshot_sha256"], ledger.money(control["nav_usd"]))
                and actual == expected, "r29_short_control", model=out["model"], date=out["date"])
