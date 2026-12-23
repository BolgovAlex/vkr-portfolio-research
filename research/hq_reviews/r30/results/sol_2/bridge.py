"""Один переход счета Sol 2 и очереди Terra B на следующую сессию"""

from copy import deepcopy
from dataclasses import dataclass

from research.hq_reviews.r26.results.sol_1.decision import DecisionInput
from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger
from research.hq_reviews.r27.results.sol_2 import inputs, window as r27
from research.hq_reviews.r28.results.sol_2 import assembly
from research.hq_reviews.r28.results.terra_b import r28_terra_b as producer
from research.hq_reviews.r29.results.sol_2 import consumption
from research.hq_reviews.r29.results.terra_b import conditions

from . import pinned, rights
from .pinned import decode, digest, encode


DAY_FIELDS = {"slot", "date", "previous_date", "account_sha256", "queue_sha256", "positions_sha256", "phase_sha256"}
INPUT_ERRORS = (ValueError, KeyError, TypeError, AttributeError, OSError, ZeroDivisionError)


@dataclass(frozen=True)
class Snapshots:
    account: bytes
    queue: bytes


@dataclass(frozen=True)
class SnapshotPin:
    path: str
    model: str
    signal: str
    slot: str
    date: str
    account_sha256: str
    queue_sha256: str


@dataclass(frozen=True)
class ExecutionPin:
    path: str
    slot: str
    orders_sha256: str
    packets_sha256: str
    fills_sha256: str


@dataclass(frozen=True)
class Handoff:
    previous: dict
    decision: DecisionInput
    inventory: bytes


@dataclass(frozen=True)
class DayResult:
    status: str
    through: str
    committed: bool = False
    snapshots: Snapshots | None = None
    pin: SnapshotPin | None = None
    valuation: ledger.Daily | None = None
    handoff: Handoff | None = None
    issues: tuple[dict, ...] = ()
    conditions: tuple[dict, ...] = ()
    events: tuple[dict, ...] = ()
    event_terms: tuple[dict, ...] = ()
    outcomes: tuple[ledger.Trade, ...] = ()
    day: bytes | None = None
    day_sha256: str = ""
    result_sha256: str = ""


def seal_pair(slot, state, queue):
    snapshot = ledger.snapshot(state)
    pair = Snapshots(encode(snapshot), queue)
    pin = SnapshotPin(slot["path"], slot["model"], slot["signal"], slot["slot"], state.as_of,
                      digest(pair.account), digest(pair.queue))
    return pair, pin, snapshot["sha256"]


def bind_execution(window, slot, day, account, files, pin):
    if day != window.execution:
        r27.require(files is None and pin is None, window, "phase", "outcomes_on_nonexecution_day", date=day)
        return ()
    r27.require(isinstance(files, r27.PacketFiles) and isinstance(pin, ExecutionPin),
                window, "phase", "missing_confirmed_outcomes", "UNKNOWN", date=day)
    r27.require((pin.path, pin.slot) == (slot["path"], slot["slot"]), window, "phase", "execution_path_or_slot",
                date=day)
    r27.check_digest(pin.fills_sha256, window, "fills", files.fills)
    trust = r27.TrustedHashes("", pin.packets_sha256, pin.orders_sha256)
    held = dict(account.positions)
    trades = r27.bind_trades(window, files, trust, held)
    for trade in trades:
        q = trade.shares
        valid = trade.fee == 0 if not q else (
            q == trade.submitted and trade.price > 0 and trade.fee == ledger.RATE * abs(q) * trade.price
            and (trade.price <= trade.limit if q > 0 else trade.price >= trade.limit)
            and held.get(trade.security_id, 0) + q >= 0
        )
        r27.require(valid, window, "phase", "invalid_fill_or_reject", date=day, security_id=trade.security_id)
    return trades


def day_inputs(slot, day, prior, scope, held, security_ids, execution):
    # Имена искусственных документов совместимы со свидетельством штабного примера R29
    pos_ref = "SYNTHETIC_COMPLETE_PRETRADE_POSITIONS" if scope == "SYNTHETIC" else "R30_PINNED_ACCOUNT_PRETRADE"
    if scope == "SYNTHETIC":
        phase_ref = "SYNTHETIC_COMPLETED_TRADE_PHASE"
    elif execution is None:
        phase_ref = "R30_PINNED_SCHEDULE_NO_TRADING"
    else:
        phase_ref = f"R30_PINNED_OUTCOMES_{execution.fills_sha256}"
    common = dict(model=slot["model"], date=day, scope=scope, complete=True)
    positions = encode(dict(**common, evidence_ref=pos_ref,
                            positions={sid: {"quantity": held.get(sid, 0)} for sid in sorted(security_ids | held.keys())}))
    phase = encode(dict(**common, evidence_ref=phase_ref))
    day_doc = encode(dict(slot=slot, date=day, previous_date=prior.date, account_sha256=prior.account_sha256,
                          queue_sha256=prior.queue_sha256, positions_sha256=digest(positions), phase_sha256=digest(phase)))
    return day_doc, positions, phase


class Bridge:
    """Вызывающая программа передает независимые фиксации входа и сохраняет пару целиком"""

    def __init__(self, root, *, mode=ledger.AFTER):
        self.pins = pinned.Pins(root)
        self.root, self.mode = self.pins.root, mode
        self.pins.modules()
        rp = consumption.pinned
        self.slots = pinned.index(self.pins.table(rp.SLOTS), "slot")
        self.signals = pinned.index(self.slots.values(), "path", "model", "signal")
        if len(self.slots) != 72 or mode not in ledger.MODES:
            raise ValueError("schedule_or_settlement_mode")
        for path in (rp.SESSIONS, inputs.R25/"inputs/windows.csv", inputs.BASE/"inputs/settlement.csv",
                     inputs.R25/"inputs/universe.csv", inputs.R25/"results/sol_1/output/marks.csv"):
            self.pins.read(path)
        self.grid = inputs.grid(self.root)
        self.calendar = self.grid.sessions
        self.bundle = producer.Bundle(self.root)
        for path, digest_value in self.bundle.input_versions().items():
            if self.pins.sha(path) != digest_value:
                raise ValueError(f"unlisted_terra_b_input: {path}")
        self.pins.read(pinned.R29/"results/sol_2/input_pins.json")
        flags, _ = rp.source_keys(self.root, rp.manifest())
        self.flags = {}
        for (signal, day, sid, kind, origin), record in flags.items():
            self.flags.setdefault((signal, day), {})[signal, day, sid, kind, origin] = record

    def opening(self, slot, window, day, pair, pin, anchors, synthetic):
        r27.require(ledger.valid_day(day) and window.execution <= day <= window.boundary and
                    day in self.bundle.catalog.sessions[window.signal],
                    window, "schedule", "session_outside_slot", date=day)
        previous_dates = [window.signal, *(d for d in self.bundle.catalog.sessions[window.signal] if d < day)]
        previous_date = previous_dates[-1]
        source = slot
        if day == window.execution and slot["previous_slot"]:
            source = self.slots[slot["previous_slot"],]
            r27.require((source["path"], source["model"], source["end"]) == (slot["path"], slot["model"], previous_date),
                        window, "schedule", "incompatible_previous_slot", date=day)
        r27.require(isinstance(pin, SnapshotPin) and
                    (pin.path, pin.model, pin.signal, pin.slot, pin.date) ==
                    (source["path"], source["model"], source["signal"], source["slot"], previous_date),
                    window, "checkpoint", "previous_path_book_slot_or_session", date=day)
        r27.check_digest(pin.account_sha256, window, "account", pair.account)
        r27.check_digest(pin.queue_sha256, window, "queue", pair.queue)
        account = ledger.restore(decode(pair.account), self.calendar)
        r27.require((account.model, account.as_of, account.mode) == (slot["model"], previous_date, self.mode),
                    window, "checkpoint", "account_book_date_or_mode", date=day)
        decode(pair.queue)
        queue = self.bundle.window.restore_checkpoint(self.bundle.catalog, window.model, pair.queue, pin.queue_sha256)
        r27.require(queue["asof"] == previous_date, window, "checkpoint", "queue_previous_session", date=day)
        r27.require(not synthetic or queue["scope"] == "SYNTHETIC", window, "checkpoint",
                    "synthetic_permission_on_archive", date=day)
        rights.compare(window, account, queue, anchors)
        return account, queue

    def successor(self, slot, window, state, valuation, closes, snapshot_sha):
        if state.as_of != window.boundary or window.boundary_type != "SIGNAL":
            return None
        next_slot = self.signals[slot["path"], window.model, state.as_of]
        r27.require(next_slot["previous_slot"] == slot["slot"], window, "next_signal", "successor_slot_mismatch",
                    date=state.as_of)
        obj = r27.decision_input(state, valuation, self.grid.signal_data(state.as_of), closes)
        inventory = assembly.inventory_bytes(obj, next_slot["forecast_sha256"])
        previous = dict(slot=dict(slot), snapshot_sha256=snapshot_sha, inventory_sha256=digest(inventory))
        return Handoff(previous, obj, inventory)

    def advance_day(self, slot, date, snapshots, prior, *, quote, handle_day, origin_tape, origin_sha256,
                    execution=None, execution_pin=None, synthetic=False, expected_evidence_sha256=None,
                    resolve=conditions.resolve):
        """Получить обе версии закрытия или сохранить подтвержденную входную пару"""
        slot = dict(slot) if isinstance(slot, dict) else {}
        through = prior.date if isinstance(prior, SnapshotPin) else ""
        verified = False
        adapter = None
        document = None
        result_sha = ""
        context = {k: slot.get(k, "") for k in ("path", "model", "signal", "execution")}

        def stopped(items):
            logged = tuple(dict(row, applied=False) for row in adapter.log) if adapter else ()
            records = tuple({**context, "date": date, **item} for item in items)
            return DayResult(assembly.status_of(records), through,
                             snapshots=snapshots if verified else None, pin=prior if verified else None,
                             issues=records, conditions=logged, day=document,
                             day_sha256=digest(document) if document else "", result_sha256=result_sha)

        try:
            if self.slots.get((slot.get("slot"),)) != slot or slot.get("authorization") != "NOT_GRANTED":
                return stopped((dict(status="STOP", action="schedule", reason="slot_not_pinned"),))
            if type(synthetic) is not bool:
                return stopped((dict(status="STOP", action="condition_input", reason="synthetic_mode_must_be_boolean"),))
            window = self.grid.window(slot["signal"], slot["model"], self.mode)
            anchors = assembly.origin_terms(window, origin_tape, origin_sha256, date)
            account, before = self.opening(slot, window, date, snapshots, prior, anchors, synthetic)
            verified = True
            trades = bind_execution(window, slot, date, account, execution, execution_pin)
            trading, after_quantities = assembly.needed_prices(account, trades)

            def bound_quote(day, sid):
                try:
                    row = quote(day, sid)
                except Exception:
                    return dict(signal=window.signal, date=day, security_id=sid, status="STOP", reason="quote_refused")
                if isinstance(row, dict) and (row.get("path"), row.get("model")) != (slot["path"], window.model):
                    return dict(signal=window.signal, date=day, security_id=sid, status="STOP",
                                reason="quote_path_or_model_mismatch")
                return row

            marked, price_faults = assembly.read_prices(window, date, after_quantities | trading, trading, bound_quote)
            closes = {mark.security_id: mark.usd for mark in marked}
            fill_faults = [assembly.issue(window, date, "STOP", "execution_price", "fill_close_mismatch",
                                          security_id=t.security_id)
                           for t in trades if t.shares and t.security_id in closes and t.price != closes[t.security_id]]
            if fill_faults or any(item["action"] == "execution_price" for item in price_faults):
                return stopped((*price_faults, *fill_faults))

            held = dict(account.positions)
            catalog = self.bundle.catalog
            ids = set(catalog.universe[window.signal]) | {r["security_id"] for r in catalog.source_rows(window.signal, date)}
            document, position_bytes, phase = day_inputs(slot, date, prior, before["scope"], held, ids, execution_pin)
            try:
                response = handle_day(self.root, dict(slot), document, digest(document), snapshots.queue,
                                      position_bytes, phase, synthetic=synthetic)
                native = deepcopy(response["result"])
                result_sha = conditions.result_sha256(native)
            except Exception as error:
                reason = getattr(error, "reason", "terra_b_handler_refused")
                return stopped((*price_faults, dict(status="STOP", action="terra_b_window", reason=reason)
                                | getattr(error, "key", {})))
            expected = {(window.model, *key): row for key, row in self.flags.get((window.signal, date), {}).items()}
            proof = response.get("evidence")
            proof_pin = consumption.EvidencePin(slot["path"], window.model, window.signal, date, prior.date,
                                                prior.queue_sha256, expected_evidence_sha256)
            proof_faults = []

            def verify(root, bound_slot, before_sha, value, evidence, evidence_sha256):
                try:
                    check = decode(evidence)
                    if check["position_pins"].get(date) != digest(position_bytes):
                        raise ValueError("evidence_pretrade_positions_mismatch")
                    if (check["phase_sha256"], check["queue_sha256"], check["slot"], check["session"]) != (
                        digest(phase), prior.queue_sha256, slot, date,
                    ):
                        raise ValueError("evidence_day_phase_or_queue_mismatch")
                    rows = resolve(root, bound_slot, before_sha, value, evidence, evidence_sha256)
                    if any(row["action_status"] == "CONDITIONAL" and row.get("result_sha256") != result_sha
                           for row in rows):
                        raise ValueError("resolved_result_hash_mismatch")
                    return rows
                except INPUT_ERRORS as error:
                    reason = getattr(error, "reason", str(error))
                    proof_faults.append(assembly.issue(window, date, "STOP", "condition_evidence", reason))
                    raise

            adapter = consumption.EventAdapter(self.root, slot, window, {date: expected}, {date: proof_pin},
                                               {date: proof}.get, verify, synthetic is True, lambda _: held)
            feed = adapter.adapt(date, prior.date, native)
            events, overnight, event_faults = assembly.events_for_day(window, date, prior.date, feed, anchors)
            faults = [*price_faults, *event_faults, *adapter.failures, *proof_faults]
            if faults:
                return stopped(faults)

            coverage = "SYNTHETIC_ONLY" if before["scope"] == "SYNTHETIC" else "UNKNOWN_REAL_WORLD_COMPLETENESS"
            r27.require(native.get("source_completeness") == coverage, window, "rights", "terra_b_scope_mismatch",
                        date=date)
            step = ledger.advance(account, self.calendar,
                                  ledger.Session(date, trades, tuple(events), closes, True, tuple(overnight)))
            if step.issues:
                return stopped(step.issues)
            queue_raw = native["checkpoint"]
            queue_sha = native["checkpoint_sha256"]
            r27.check_digest(queue_sha, window, "returned_queue", queue_raw)
            after = self.bundle.window.restore_checkpoint(catalog, window.model, queue_raw, queue_sha)
            r27.require((after["asof"], after["scope"]) == (date, before["scope"]), window, "rights",
                        "returned_queue_date_or_scope", date=date)
            rights.transition(window, date, before, after, (*events, *overnight), held)
            rights.compare(window, step.state, after, anchors)
            pair, pin, snapshot_sha = seal_pair(slot, step.state, queue_raw)
            handoff = self.successor(slot, window, step.state, step.valuation, closes, snapshot_sha)
            log = tuple(dict(row, applied=True) for row in adapter.log)
            return DayResult("CONDITIONAL" if log else "PASS", date, True, pair, pin, step.valuation, handoff,
                             conditions=log, events=feed.events, event_terms=feed.event_terms, outcomes=trades,
                             day=document, day_sha256=digest(document), result_sha256=result_sha)
        except ledger.LedgerError as error:
            return stopped((error.issue,))
        except INPUT_ERRORS as error:
            status = getattr(error, "status", "STOP")
            problem = getattr(error, "reason", "invalid_or_unproved_session_input")
            key = getattr(error, "key", {})
            return stopped((dict(status=status, action="session", reason=problem) | (key if isinstance(key, dict) else {}),))
