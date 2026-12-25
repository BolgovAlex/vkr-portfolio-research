"""Проверки отказов одного дня и двух снимков"""

from unittest.mock import patch

from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger
from research.hq_reviews.r30.results.sol_2.bridge import seal_pair
from research.hq_reviews.r30.results.sol_2.pinned import decode, digest, encode
from research.hq_reviews.r30.results.terra_b.session import step
from research.hq_reviews.r31.results.sol_2.replay import require

from . import carry, fixtures
from .pinned import FIRST, LAST, SIGNAL


EMPTY = "2020-02-04"
RELEASE = "2020-02-06"
PAYX = "CUSIP.704326107"


def keep_previous(result, pair, before, status, reason):
    require(not result.committed and not result.handoff and result.snapshots == pair and result.pin == before
            and result.through == before.date and result.status == status
            and reason in {row["reason"] for row in result.issues},
            "expected_unchanged_pair_after_refusal", date=before.date, case=reason)


def observation(label, date, pair, pin, result, calls):
    return dict(case=label, scope="TEST_ONLY", authorization="NOT_GRANTED", date=date, status=result.status,
                through=result.through, provider_calls=calls, account_before=pin.account_sha256,
                queue_before=pin.queue_sha256, account_after=digest(result.snapshots.account),
                queue_after=digest(result.snapshots.queue),
                reason="|".join(sorted({row["reason"] for row in result.issues})))


def missing_held_close(root, spec, document):
    bridge = spec.bridge
    slot = bridge.signals["nominal", "H", SIGNAL]
    queue, _ = bridge.bundle.fixtures.empty_before(bridge.bundle.catalog, "H", SIGNAL, EMPTY)
    marks = decode(document.prices)["marks"]
    missing = sorted({row["security_id"] for row in bridge.grid.universe[LAST]} - marks.keys())
    sid = missing[0] if missing else "SYNTHETIC.MISSING_CLOSE"
    seed = ledger.initial("H", FIRST, bridge.mode, "100000", {sid: 1})
    pair, pin, _ = seal_pair(slot, seed, queue)
    calls = []

    def provide(*args):
        calls.append(True)
        return document.provide(*args)

    result = carry.advance(root, slot, EMPTY, pair, pin, **(fixtures.arguments(document) | {"provider": provide}))
    keep_previous(result, pair, pin, "UNKNOWN", "held_security_price_missing")
    require(len(calls) == 1 and any(row.get("security_id") == sid and row["status"] == "UNKNOWN"
                                   for row in result.issues), "unknown_close_key", date=EMPTY)
    return observation("unknown_held_close", EMPTY, pair, pin, result, len(calls)), result


def lose_old_right(root, spec, document, previous):
    slot = spec.bridge.signals["nominal", "H", SIGNAL]
    pair, pin = previous
    date = document.record["date"]
    original = carry.rolling.advance_day
    calls = []

    def remove_right(*args, **kwargs):
        output = step(*args, **kwargs)
        native = output["result"]
        draft = decode(native["checkpoint"])
        prior_rights = draft["ledger_state"]["rights"]
        draft["ledger_state"]["rights"] = [r for r in prior_rights if r["security_id"] != PAYX]
        require(len(prior_rights) == len(draft["ledger_state"]["rights"]) + 1, "missing_fixture_old_right")
        native["checkpoint"] = encode(draft)
        native["checkpoint_sha256"] = digest(native["checkpoint"])
        return output

    def intercepted(*args, **kwargs):
        return original(*args, **dict(kwargs, handle_day=remove_right))

    def provide(*args):
        calls.append(True)
        return document.provide(*args)

    with patch.object(carry.rolling, "advance_day", intercepted):
        result = carry.advance(root, slot, date, pair, pin, **(fixtures.arguments(document) | {"provider": provide}))
    keep_previous(result, pair, pin, "STOP", "queue_right_disappeared_or_unproved")
    require(len(calls) == 1, "lost_right_example_provider_count")
    return observation("lost_old_right", date, pair, pin, result, len(calls)), result


def refusal(root, spec, document, previous, label):
    slot = spec.bridge.signals["nominal", "H", SIGNAL]
    pair, pin = previous
    date = document.record["date"]
    values = fixtures.arguments(document)
    calls = []

    def altered(*args):
        calls.append(True)
        reply = document.provide(*args)
        if label == "changed_rate":
            terms = decode(reply["terms"])
            terms["terms"][0]["per_share"] = "0.91"
            reply["terms"] = encode(terms)
        return reply

    values["provider"] = altered
    if label == "missing_empty_document":
        values["source_day"] = None
        expected = "UNKNOWN", "missing_source_document", 0
    elif label == "rehashed_prices":
        changed = dict(decode(document.prices))
        changed["marks"].pop(next(iter(changed["marks"])))
        values["prices_day"] = encode(changed)
        values["prices_sha256"] = digest(values["prices_day"])
        expected = "STOP", "prices_pin_not_in_manifest", 0
    else:
        expected = "STOP", "provider_term_values_mismatch", 1
    result = carry.advance(root, slot, date, pair, pin, **values)
    keep_previous(result, pair, pin, expected[0], expected[1])
    require(len(calls) == expected[2], "unexpected_provider_call_count", case=label)
    return observation(label, date, pair, pin, result, len(calls)), result


def probes(root, spec, days, report):
    if not {("H", d) for d in (FIRST, EMPTY, "2020-02-05")} <= report.states.keys():
        return
    yield missing_held_close(root, spec, days[EMPTY])
    yield lose_old_right(root, spec, days["2020-02-05"], report.states["H", EMPTY])
    yield refusal(root, spec, days[EMPTY], report.states["H", FIRST], "missing_empty_document")
    yield refusal(root, spec, days[EMPTY], report.states["H", FIRST], "rehashed_prices")
    yield refusal(root, spec, days[RELEASE], report.states["H", "2020-02-05"], "changed_rate")
