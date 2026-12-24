"""Изолированные проверки одного дня и намеренно измененных входов"""

from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger
from research.hq_reviews.r27.results.sol_2 import inputs
from research.hq_reviews.r30.results.sol_2 import bridge as r30
from research.hq_reviews.r30.results.sol_2.pinned import decode, digest, encode
from research.hq_reviews.r31.results.sol_2.replay import require

from . import day
from .fixtures import PhysicalDays


VZ = "CUSIP.92343V104"
PAYX = "CUSIP.704326107"
JUNE, MAY = "2020-06-12", "2020-05-29"
JUNE_BLOCKED = (("CUSIP.233331107", "dividends"), ("CUSIP.58933Y105", "dividends"))
T_DATE, T_SIGNAL = "2020-10-08", "2020-09-30"
PFE_DATE, PFE_SIGNAL = "2020-11-17", "2020-10-30"


def event_only(bridge, prepared, directory):
    keys = {key for key, entry in prepared.items() if entry.record["example"] == "EVENT_ONLY"}
    physical = PhysicalDays(directory/"event_only", prepared, keys)
    flagged = 0
    for signal, date in sorted(keys):
        source, sha = physical.read(signal, date)
        slot = bridge.signals["nominal", "H", signal]
        checked = day.check_source(bridge, slot, date, source, sha, physical.provider)
        require(checked.reply_matches and checked.blocked and len(checked.issues) == len(checked.blocked) and
                all(r["source_status"] == "STOP" for r in checked.issues), "event_only_status", date=date)
        if date == JUNE:
            require(checked.records == 3 and checked.admitted == 1 and checked.blocked == JUNE_BLOCKED,
                    "june_mixed_source_keys", date=date)
        if date == PFE_DATE:
            require(checked.blocked == (("CUSIP.717081103", "splits"),), "pfe_basis_must_stop", date=date)
        if date == T_DATE:
            require(checked.blocked == (("CUSIP.00206R102", "dividends"),), "t_must_stop", date=date)
        flagged += len(checked.blocked)
        yield dict(signal=signal, date=date, scope="TEST_ONLY", authorization="NOT_GRANTED", status="STOP",
                   records=checked.records, admitted=checked.admitted, source_stops=len(checked.blocked),
                   blocked_keys="|".join(sid + "/" + kind for sid, kind in checked.blocked),
                   source_sha256=sha, terms_sha256=digest(checked.terms), provider="LOCAL_FIXTURE"), checked.issues
    require(len(keys) == 13 and flagged == 14 and physical.reads == physical.calls, "event_only_coverage")


def isolated_pair(bridge, prepared, sid, origin):
    terms = decode(prepared[inputs.START, origin].terms)["terms"]
    row, = [r for r in terms if r["security_id"] == sid]
    book = "H"
    previous_slot = bridge.signals["nominal", book, inputs.START]
    next_slot = bridge.signals["nominal", book, inputs.JAN]
    count = 2
    rate, payment = row["per_share"], row["planned"]
    amount = count * ledger.money(rate)
    native = bridge.bundle.fixtures.synthetic_right(
        bridge.bundle.catalog, inputs.START, origin, inputs.JAN, sid, rate, payment, count,
    )
    old = ledger.Right(sid, origin, payment, amount)
    seed = ledger.State(book, inputs.JAN, bridge.mode, ledger.money("100000"), (), rights=(old,))
    pair, before, _ = r30.seal_pair(previous_slot, seed, native["checkpoint"])
    next_window = bridge.grid.window(inputs.JAN, book, bridge.mode)
    package = inputs.seal_files(next_window, [], [])
    lock = r30.ExecutionPin(next_slot["path"], next_slot["slot"], digest(package.orders), digest(package.packets),
                            digest(package.fills))
    return pair, before, next_slot, package, lock, old


def carry(bridge, prepared, physical):
    for label, sid, origin in (("open_right_after_boundary", PAYX, inputs.JAN),
                               ("payment_without_new_origins", VZ, "2020-01-09")):
        pair, before, slot, package, lock, old = isolated_pair(bridge, prepared, sid, origin)
        raw, expected = physical.read(inputs.JAN, inputs.FEB)
        calls_before = len(physical.calls)

        def unexpected(*args):
            raise AssertionError("price_requested_on_empty_test_account")

        result = day.advance(bridge, slot, inputs.FEB, pair, before, source_day=raw, source_sha256=expected,
                             provider=physical.provider, quote=unexpected, execution=package, execution_pin=lock)
        paid = old.amount if old.planned == inputs.FEB else ledger.ZERO
        require(result.committed and result.status == "PASS" and result.carried_terms == 1 and result.session_terms == 0
                and len(physical.calls) == calls_before + 1 and result.valuation.rights == old.amount - paid
                and result.valuation.settled == 100000 + paid and not result.handoff
                and {r["type"] for r in result.events} == ({ledger.PAYMENT} if paid else set())
                and before.account_sha256 != result.pin.account_sha256 and before.queue_sha256 != result.pin.queue_sha256,
                "nonzero_right_on_empty_day_mismatch", security_id=sid)
        yield dict(case=label, scope="TEST_ONLY", authorization="NOT_GRANTED", date=inputs.FEB,
                   security_id=sid, origin=origin, planned=old.planned, source_records=0, provider_calls=1,
                   before_right_usd=ledger.text(old.amount), after_right_usd=ledger.text(result.valuation.rights),
                   paid_usd=ledger.text(paid), account_before=before.account_sha256, queue_before=before.queue_sha256,
                   account_after=result.pin.account_sha256, queue_after=result.pin.queue_sha256)


def before_day(bridge, signal, date, holdings=None):
    slot = bridge.signals["nominal", "H", signal]
    days = bridge.bundle.catalog.sessions[signal]
    i = days.index(date)
    previous = days[i-1] if i else signal
    previous_slot = bridge.slots[slot["previous_slot"],] if i == 0 and slot["previous_slot"] else slot
    queue, _ = bridge.bundle.fixtures.empty_before(bridge.bundle.catalog, "H", signal, date)
    initial = ledger.initial("H", previous, bridge.mode, "100000", holdings or {})
    pair, pin, _ = r30.seal_pair(previous_slot, initial, queue)
    return slot, pair, pin


REFUSALS = {
    "source_sha_mismatch": ("STOP", "source_day_sha256_mismatch", 0),
    "source_replaced_and_rehashed": ("STOP", "source_day_pin_not_in_manifest", 0),
    "missing_source": ("UNKNOWN", "missing_source_document", 0),
    "missing_new_term": ("STOP", "provider_term_keys_or_order_mismatch", 1),
    "duplicate_new_term": ("STOP", "provider_duplicate_term_key", 1),
    "other_terms_date": ("STOP", "provider_terms_context_mismatch", 1),
    "other_rate": ("STOP", "provider_term_values_mismatch", 1),
    "missing_blocked_key": ("STOP", "provider_blocked_keys_mismatch", 1),
    "confirmed_mixed_day_stops": ("STOP", "source_stop_before_quantity", 1),
    "provider_refuses": ("STOP", "provider_refused", 1),
}


def refusal(bridge, prepared, label):
    signal, date = (MAY, JUNE) if label in ("missing_blocked_key", "confirmed_mixed_day_stops") else (
        inputs.START, "2020-01-02")
    slot, pair, pin = before_day(bridge, signal, date)
    item = prepared[signal, date]
    raw, expected = item.raw, item.record["source_sha256"]
    if label == "source_sha_mismatch":
        raw += b" "
    if label == "source_replaced_and_rehashed":
        raw = encode(dict(decode(raw), events=[]))
        expected = digest(raw)
    if label == "missing_source":
        raw = None
    calls = []
    quotes = []

    def provider(received, day_date, payload, pin_sha):
        require(received == slot and day_date == date and payload == raw and pin_sha == expected,
                "provider_received_other_day")
        calls.append(day_date)
        if label == "provider_refuses":
            raise ValueError("fixture_provider_error")
        doc, blocked = decode(item.terms), list(item.blocked)
        if label == "missing_new_term":
            doc["terms"].clear()
        if label == "duplicate_new_term":
            doc["terms"].append(dict(doc["terms"][0]))
        if label == "other_terms_date":
            doc["date"] = "2020-01-03"
        if label == "other_rate":
            doc["terms"][0]["per_share"] = "0.91"
        if label == "missing_blocked_key":
            blocked.pop()
        return dict(terms=encode(doc), blocked=blocked)

    def quote(*args):
        quotes.append(args)
        raise AssertionError("prices_requested_after_rejected_input")

    result = day.advance(bridge, slot, date, pair, pin, source_day=raw, source_sha256=expected,
                         provider=provider, quote=quote)
    status, reason, count = REFUSALS[label]
    reasons = {row["reason"] for row in result.issues}
    require(result.status == status and reason in reasons and not result.committed and result.handoff is None and
            result.through == pin.date and result.snapshots == pair and len(calls) == count and not quotes,
            "expected_unchanged_pair_after_refusal", case=label)
    if date == JUNE:
        require({(row["security_id"], row["type"]) for row in result.issues if row.get("source_status") == "STOP"}
                == set(JUNE_BLOCKED), "both_june_stops_must_remain", date=date)
    return dict(case=label, scope="TEST_ONLY", authorization="NOT_GRANTED", date=date, status=result.status,
                reasons="|".join(sorted(reasons)), through=result.through, provider_calls=len(calls),
                account_before=pin.account_sha256, queue_before=pin.queue_sha256,
                account_after=digest(result.snapshots.account), queue_after=digest(result.snapshots.queue)), result
