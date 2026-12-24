"""Отдельные проверки прав и двух снимков с действующим Terra B R30"""

import json

from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger
from research.hq_reviews.r27.results.sol_2 import inputs
from research.hq_reviews.r30.results.sol_2 import bridge as r30
from research.hq_reviews.r30.results.sol_2 import cases as fixture
from research.hq_reviews.r30.results.sol_2.pinned import decode, digest, encode
from research.hq_reviews.r30.results.terra_b.session import step

from . import pinned, rolling
from .replay import require
from .source import pack


VZ = "CUSIP.92343V104"
MDLZ = "CUSIP.609207105"
END, BEFORE_END = "2020-12-30", "2020-12-29"
JUNE_CASES = ("matched", "baseline", "wrong_bytes", "held_mrk", "other_quantity",
              "other_path", "lost_phase", "missing_price")


def keep_previous(result, pair, date, status, reason):
    require(not result.committed and not result.handoff and result.snapshots == pair and result.through == date
            and result.status == status and reason in {r["reason"] for r in result.issues},
            "expected_unchanged_pair", date=date, case=reason)


def june_case(bridge, sources, sample, variant):
    qty = 7 if variant == "other_quantity" else 3
    mrk = int(variant == "held_mrk")
    held = {fixture.VRSK: qty}
    if mrk:
        held[fixture.MRK] = mrk
    slot = bridge.signals["nominal", "H", fixture.MAY]
    initial = ledger.initial("H", fixture.JUNE_PRIOR, bridge.mode, "100000", held)
    pair, before, _ = r30.seal_pair(slot, initial, sample.queue)
    proof = sample.proof + b" " if variant == "wrong_bytes" else sample.proof
    raw, expected = sources.document(fixture.MAY, fixture.JUNE)
    calls = []

    def handle(root, source, document, day_sha256, queue, positions, phase, **kwargs):
        calls.append(decode(document)["date"])
        if variant == "other_path":
            source = bridge.signals["zero", "H", fixture.MAY]
        if variant == "lost_phase":
            phase = b""
        return step(root, source, document, day_sha256, queue, positions, phase, **kwargs)

    def quote(date, sid):
        row = fixture.quote_for(slot)(date, sid)
        if variant == "missing_price" and sid == fixture.VRSK:
            row.update(status="UNKNOWN", source_status="UNKNOWN", reason="missing_required_close")
        return row

    testing = variant != "baseline"
    result = rolling.advance_day(bridge, slot, fixture.JUNE, pair, before, source_terms=raw, source_sha256=expected,
                                 quote=quote, handle_day=handle, test_only=True, synthetic=testing,
                                 proof=proof if testing else None, proof_sha256=sample.proof_sha if testing else None)
    require(calls == [fixture.JUNE], "expected_real_terra_b_session", case=variant)
    return result, pair, qty, mrk


def june(bridge, pins, sources):
    control = pinned.index(pins.table(pinned.R31/"inputs/failures.csv"), "case")
    sample = fixture.June(bridge)
    for label in JUNE_CASES:
        result, pair, qty, mrk = june_case(bridge, sources, sample, label)
        want = control[label,]
        matched = (result.committed and result.status == "CONDITIONAL" and len(result.conditions) == 2 and
                   all(r["source_status"] == "STOP" and r["applied"] for r in result.conditions))
        require(matched if label == "matched" else not result.committed and result.snapshots == pair,
                "june_atomic_transition", case=label)
        before, after = pair, result.snapshots
        applied = sum(row["applied"] for row in result.conditions)
        rights = ledger.text(result.valuation.rights) if result.committed else ""
        fields = dict(status=result.status, through=result.through, applied=str(applied), committed=str(int(result.committed)),
                      new_right_usd=rights, account_before=digest(before.account), queue_before=digest(before.queue),
                      account_after=digest(after.account), queue_after=digest(after.queue))
        require((qty, mrk) == (int(want["vrsk_shares"]), int(want["mrk_shares"])) and
                all(want[key] == value for key, value in fields.items()), "june_hq_pair_control", case=label)
        yield dict(case=label, date=fixture.JUNE, scope="TEST_ONLY", authorization="NOT_GRANTED",
                   vrsk_shares=qty, mrk_shares=mrk, **fields), result


def closed_receipt(label, date, before, result, *, sid, payment, amount, paid="0"):
    after = result.snapshots if result.snapshots is not None else before
    return dict(case=label, scope="TEST_ONLY", authorization="NOT_GRANTED", date=date,
                through=result.through, status=result.status, committed=int(result.committed),
                security_id=sid, planned=payment, right_amount_usd=amount, paid_usd=paid,
                account_before=digest(before.account), queue_before=digest(before.queue),
                account_after=digest(after.account), queue_after=digest(after.queue))


def month_boundary(bridge, sources):
    """Вернуть январский вход Sol 1 и провести отдельную выплату 03.02"""
    calendar, factory = bridge.bundle.catalog, bridge.bundle.fixtures
    slot = bridge.signals["nominal", "H", inputs.START]
    date, previous, origin = inputs.JAN, "2020-01-30", "2020-01-09"
    old, = [r for r in sources.table[inputs.START, origin] if r["security_id"] == VZ]
    rate, payment = old["per_share"], old["planned"]
    quantity = 2
    amount = ledger.money(rate) * quantity
    native = factory.synthetic_right(calendar, inputs.START, origin, previous, VZ, rate, payment, quantity)
    right = ledger.Right(VZ, origin, payment, amount)
    seed = ledger.State("H", previous, bridge.mode, ledger.money("100000"), ((VZ, quantity),), rights=(right,))
    pair, pin, _ = r30.seal_pair(slot, seed, native["checkpoint"])
    data, sha = sources.document(inputs.START, date)
    mark, = [r["mark_usd"] for r in bridge.grid.marks[date] if r["security_id"] == VZ]
    out = rolling.advance_day(bridge, slot, date, pair, pin, source_terms=data, source_sha256=sha, test_only=True,
                              quote=fixture.quote_for(slot, mark))
    require(out.status == "PASS" and out.committed and out.handoff and out.valuation.rights == amount and
            out.valuation.settled == seed.cash, "month_end_must_carry_old_right", date=date)
    received = out.handoff
    require(received.previous["slot"] == slot and received.previous["inventory_sha256"] == digest(received.inventory)
            and received.previous["snapshot_sha256"] == decode(out.snapshots.account)["sha256"] and
            ledger.money(received.decision.state["rights_usd"]) == amount, "wrong_open_right_handoff", date=date)

    successor = bridge.signals["nominal", "H", date]
    window = bridge.grid.window(date, "H", bridge.mode)
    files = inputs.seal_files(window, [], [])
    execution = r30.ExecutionPin(successor["path"], successor["slot"], digest(files.orders), digest(files.packets),
                                 digest(files.fills))
    february, external_sha = sources.document(date, payment)
    require(not decode(february)["terms"], "payment_only_day_must_have_no_new_origin")
    paid = rolling.advance_day(bridge, successor, payment, out.snapshots, out.pin, source_terms=february,
                               source_sha256=external_sha, test_only=True, quote=fixture.quote_for(successor, mark),
                               execution=files, execution_pin=execution)
    require(paid.committed and paid.status == "PASS" and paid.valuation.rights == 0 and
            paid.valuation.settled == seed.cash + amount and
            [r["security_id"] for r in paid.events if r["type"] == ledger.PAYMENT] == [VZ],
            "old_right_not_paid_on_its_session", date=payment)
    amount_text = ledger.text(amount)
    example = dict(scope="TEST_ONLY", authorization="NOT_GRANTED", date=date, previous=received.previous,
                   next_slot=successor["slot"], decision_state=received.decision.state, inventory=json.loads(received.inventory),
                   right=dict(security_id=VZ, origin=origin, planned=payment, per_share=rate, amount_usd=amount_text),
                   paid_on=paid.through, paid_usd=amount_text, actual_cash="UNKNOWN")
    return (out, paid), example, (
        closed_receipt("month_boundary", date, pair, out, sid=VZ, payment=payment, amount=amount_text),
        closed_receipt("payment_next_month", payment, out.snapshots, paid, sid=VZ, payment=payment,
                       amount=amount_text, paid=amount_text),
    )


def terminal_input(bridge, shares=3):
    slot = bridge.signals["nominal", "H", "2020-11-30"]
    queue, _ = bridge.bundle.fixtures.empty_before(bridge.bundle.catalog, "H", slot["signal"], END)
    seed = ledger.initial("H", BEFORE_END, bridge.mode, "100000", {MDLZ: shares} if shares else {})
    pair, pin, _ = r30.seal_pair(slot, seed, queue)
    return slot, pair, pin


def last_day(bridge, sources):
    slot, pair, pin = terminal_input(bridge)
    raw, sha = sources.document(slot["signal"], END)
    result = rolling.advance_day(bridge, slot, END, pair, pin, source_terms=raw, source_sha256=sha,
                                 test_only=True, quote=fixture.quote_for(slot))
    require(result.status == "PASS" and result.committed, "post_period_right_not_admitted", date=END)
    rights, = decode(result.snapshots.account)["rights"]
    require(not result.handoff and result.valuation.rights == ledger.money("0.945")
            and result.valuation.settled == 100000 and rights["planned"] == "2021-01-14",
            "post_period_right_not_carried", date=END)
    return closed_receipt("payment_after_sample", END, pair, result, sid=MDLZ,
                          payment=rights["planned"], amount=ledger.text(result.valuation.rights)), result


def unknown_rate(bridge, sources):
    slot, pair, pin = terminal_input(bridge, shares=0)
    data = [dict(row, per_share="UNKNOWN") for row in sources.table[slot["signal"], END]]
    raw = pack(slot["signal"], END, data, scope="TEST_ONLY")
    calls = []

    def unexpected(*args, **kwargs):
        calls.append(True)
        raise ValueError("unapproved_dependent_input")

    result = rolling.advance_day(bridge, slot, END, pair, pin, source_terms=raw, source_sha256=digest(raw),
                                 test_only=True, quote=unexpected, handle_day=unexpected)
    keep_previous(result, pair, BEFORE_END, "UNKNOWN", "unproved_per_share_rate")
    require(not calls, "unproved_rate_read_dependent_input")
    return closed_receipt("unknown_rate_zero_shares", END, pair, result, sid=MDLZ, payment=data[0]["planned"],
                          amount="UNKNOWN"), result


def lost_old_right(bridge, sources, accepted):
    out = accepted
    following = bridge.signals["nominal", "H", inputs.JAN]
    raw, sha = sources.document(inputs.JAN, inputs.FEB)
    window = bridge.grid.window(inputs.JAN, "H", bridge.mode)
    files = inputs.seal_files(window, [], [])
    proof = r30.ExecutionPin("nominal", following["slot"], digest(files.orders), digest(files.packets), digest(files.fills))

    def remove_right(*args, **kwargs):
        response = step(*args, **kwargs)
        native = response["result"]
        checkpoint = decode(native["checkpoint"])
        checkpoint["ledger_state"]["rights"] = [r for r in checkpoint["ledger_state"]["rights"] if r["security_id"] != VZ]
        native["checkpoint"] = encode(checkpoint)
        native["checkpoint_sha256"] = digest(native["checkpoint"])
        return response

    result = rolling.advance_day(bridge, following, inputs.FEB, out.snapshots, out.pin, source_terms=raw, source_sha256=sha,
                                 test_only=True, quote=fixture.quote_for(following), handle_day=remove_right,
                                 execution=files, execution_pin=proof)
    keep_previous(result, out.snapshots, inputs.JAN, "STOP", "queue_right_disappeared_or_unproved")
    return closed_receipt("lost_old_right", inputs.FEB, out.snapshots, result, sid=VZ,
                          payment=inputs.FEB, amount="1.23"), result
