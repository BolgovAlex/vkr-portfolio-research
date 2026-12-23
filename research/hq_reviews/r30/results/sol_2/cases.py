"""Отдельные проверки условий, торговой фазы и сохранности прав"""

import base64
from copy import deepcopy

from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger
from research.hq_reviews.r27.results.sol_2 import inputs, window as r27
from research.hq_reviews.r28.results.sol_2 import assembly
from research.hq_reviews.r29.results.terra_b import fixtures29

from . import pinned
from .bridge import ExecutionPin, seal_pair
from .pinned import decode, digest, encode
from .replay import require
from .sample_step import archive_step, verify_call


JUNE, MAY, JUNE_PRIOR = "2020-06-12", "2020-05-29", "2020-06-11"
VRSK, DTE, MRK, SYY = "CUSIP.92345Y106", "CUSIP.233331107", "CUSIP.58933Y105", "CUSIP.871829107"
SALE_DAY, AFTER_SALE = "2020-01-02", "2020-01-03"
SOURCE_EVENTS = pinned.R25/"results/terra_b/final/events.csv"
RESOLVED = pinned.R29/"results/terra_b/output/resolved.csv"
JUNE_CASES = ("matched", "baseline", "wrong_bytes", "held_mrk", "other_quantity", "wrong_path", "copied_evidence",
              "unknown_price")


def origins(bridge, model, signal, day, sid):
    row, = [r for r in bridge.pins.table(SOURCE_EVENTS) if (r["signal"], r["date"], r["security_id"]) ==
            (signal, day, sid) and r["usability"] == "CONDITIONAL"]
    return r27.encode_csv(assembly.TERM_FIELDS, [dict(model=model, date=day, security_id=sid,
                          type=ledger.ENTITLEMENT, origin=day, planned=row["scheduled_date"],
                          per_share=row["cash_per_share_usd"])])


def quote_for(slot, value="10"):
    return lambda day, sid: dict(path=slot["path"], model=slot["model"], signal=slot["signal"],
                                 date=day, security_id=sid, status="OK", value_usd=value)


class June:
    def __init__(self, bridge):
        self.bridge = bridge
        # Та же постановка, что в events.py штаба. Хеши берутся из принятого выпуска Terra B R29
        self.sample = fixtures29.case(bridge.root, MAY, JUNE, quantities={JUNE: {VRSK: 3}})
        rows = [r for r in bridge.pins.table(RESOLVED) if r["case"] == "ZERO" and r["date"] == JUNE]
        locks = {(r["queue_sha256"], r["evidence_sha256"]) for r in rows}
        require(len(rows) == 2 and {r["security_id"] for r in rows} == {DTE, MRK} and len(locks) == 1,
                "june_reference_keys")
        before, self.proof_sha = locks.pop()
        self.proof = self.sample["evidence"]
        self.queue = base64.b64decode(decode(self.proof)["checkpoint_b64"], validate=True)
        require(digest(self.proof) == self.proof_sha and digest(self.queue) == before == self.sample["before"],
                "june_independent_r29_pins")
        self.origin_tape = origins(bridge, "H", MAY, JUNE, VRSK)

    def run(self, case, *, resolve=None, alter_result=None):
        bridge = self.bridge
        qty = 7 if case == "other_quantity" else 3
        held = {VRSK: qty}
        if case == "held_mrk":
            held[MRK] = 1
        state = ledger.initial("H", JUNE_PRIOR, bridge.mode, "100000", held)
        slot = bridge.signals["zero" if case in ("wrong_path", "copied_evidence") else "nominal", "H", MAY]
        supplied_slot = self.sample["slot"] if case == "wrong_path" else slot
        pair, pin, _ = seal_pair(supplied_slot, state, self.queue)
        proof = self.proof + b"\n" if case == "wrong_bytes" else self.proof
        calls = []

        def handle(root, actual, day, commit, queue, positions, phase, *, synthetic=False):
            doc = verify_call(bridge.bundle, actual, day, commit, queue, positions, phase)
            calls.append(doc["date"])
            require({sid: item["quantity"] for sid, item in decode(positions)["positions"].items() if item["quantity"]} ==
                    held, "june_actual_pretrade_positions")
            result = deepcopy(self.sample["result"])
            if alter_result is not None:
                alter_result(result)
            return dict(result=result, evidence=proof, evidence_sha256=digest(proof))

        priced = quote_for(slot)

        def quote(day, sid):
            row = priced(day, sid)
            return dict(row, status="UNKNOWN", source_status="UNKNOWN", reason="required_fixture_close_unproved") if (
                case == "unknown_price" and sid == VRSK
            ) else row

        checking = {} if resolve is None else dict(resolve=resolve)
        result = bridge.advance_day(slot, JUNE, pair, pin, quote=quote, handle_day=handle,
                                   origin_tape=self.origin_tape, origin_sha256=digest(self.origin_tape),
                                   synthetic=case != "baseline", expected_evidence_sha256=self.proof_sha, **checking)
        return result, pair, held, calls


def june_cases(bridge):
    cases = June(bridge)
    reference = pinned.index(bridge.pins.table(pinned.R30/"inputs/june.csv"), "case")
    for label in JUNE_CASES:
        result, pair, held, calls = cases.run(label)
        if label == "matched":
            require(result.committed and result.through == JUNE and len(result.conditions) == 2 and
                    all(r["source_status"] == "STOP" and r["applied"] for r in result.conditions) and
                    result.valuation.rights == ledger.money("0.81") and
                    len(result.events) == 1 and result.events[0]["security_id"] == VRSK,
                    "june_ordinary_vrsk_right")
        else:
            status = "UNKNOWN" if label == "unknown_price" else "STOP"
            require(not result.committed and not result.handoff and result.through == JUNE_PRIOR
                    and result.status == status and not any(r["applied"] for r in result.conditions),
                    "june_failed_transition", case=label)
            if label == "wrong_path":
                require(result.snapshots is None and not calls, "wrong_prior_path_should_precede_handler")
            else:
                require(result.snapshots == pair and calls == [JUNE], "june_rollback_pair", case=label)
        if (label,) in reference:
            control = reference[label,]
            require(result.status == control["status"] and result.through == control["through"] and
                    sum(r["applied"] for r in result.conditions) == int(control["applied"]) and
                    ledger.money(control["rights_at_last_close"]) == (result.valuation.rights if result.committed else 0),
                    "june_reference_difference", case=label)
        yield label, result, pair, held[VRSK], held.get(MRK, 0)


class Sale:
    def __init__(self, bridge):
        self.bridge = bridge
        self.slot = bridge.signals["nominal", "H", inputs.START]
        self.window = bridge.grid.window(inputs.START, "H", bridge.mode)
        queue, _ = bridge.bundle.fixtures.fresh(bridge.bundle.catalog, "H", inputs.START)
        initial = ledger.initial("H", inputs.START, bridge.mode, "100000", {SYY: 3})
        self.start, self.prior, _ = seal_pair(self.slot, initial, queue)
        self.origins = origins(bridge, "H", inputs.START, SALE_DAY, SYY)
        self.handler = archive_step(bridge.bundle)
        other = min(set(bridge.bundle.catalog.universe[inputs.START]) - {SYY})
        sold = dict(self.window.key, security_id=SYY)
        rejected = dict(self.window.key, security_id=other)
        orders = [dict(sold, held_at_signal="3", signed_order="-3", signal_mark_usd="100", order_limit_usd="100"),
                  dict(rejected, held_at_signal="0", signed_order="1", signal_mark_usd="100", order_limit_usd="1")]
        outcomes = [dict(sold, archived_fill="-3", fill_price_usd="100", commission_usd="0.09"),
                    dict(rejected, archived_fill="0", fill_price_usd="", commission_usd="0")]
        self.files = inputs.seal_files(self.window, orders, outcomes)
        self.pin = ExecutionPin("nominal", self.slot["slot"], digest(self.files.orders), digest(self.files.packets),
                                digest(self.files.fills))

    def advance(self, day, pair, prior, *, handler=None, files=None, pin=None, quote=None):
        return self.bridge.advance_day(self.slot, day, pair, prior, quote=quote or quote_for(self.slot, "100"),
                                       handle_day=handler or self.handler, origin_tape=self.origins,
                                       origin_sha256=digest(self.origins), execution=files, execution_pin=pin)

    def sale(self):
        out = self.advance(SALE_DAY, self.start, self.prior, files=self.files, pin=self.pin)
        require(out.status == "PASS" and out.committed and len(out.outcomes) == 2 and
                sum(t.shares == 0 for t in out.outcomes) == 1 and out.valuation.rights == ledger.money("1.35") and
                out.valuation.unsettled == ledger.money("299.91") and out.valuation.equity == 0 and
                len(decode(out.snapshots.account)["applied_orders"]) == 2,
                "sale_and_reject_must_preserve_pretrade_right")
        return out

    def losing_right(self, *args, **kwargs):
        response = self.handler(*args, **kwargs)
        result = deepcopy(response["result"])
        queue = decode(result["checkpoint"])
        queue["ledger_state"]["rights"] = [r for r in queue["ledger_state"]["rights"] if r["security_id"] != SYY]
        result["checkpoint"] = encode(queue)
        result["checkpoint_sha256"] = digest(result["checkpoint"])
        return dict(response, result=result)


def sale_cases(bridge):
    sample = Sale(bridge)
    sold = sample.sale()
    yield "sale_pretrade_right", sold, sample.start, 0, 0
    result = sample.advance(AFTER_SALE, sold.snapshots, sold.pin, handler=sample.losing_right)
    require(not result.committed and result.status == "STOP" and result.through == SALE_DAY and
            result.snapshots == sold.snapshots and {"queue_right_disappeared_or_unproved"} <=
            {r["reason"] for r in result.issues}, "lost_old_right_must_rollback")
    yield "lost_old_right", result, sold.snapshots, 0, 0
