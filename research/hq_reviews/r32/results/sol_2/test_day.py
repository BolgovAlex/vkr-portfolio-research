"""Авторские проверки допуска одной сессии Sol 2"""

from dataclasses import replace
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger
from research.hq_reviews.r27.results.sol_2 import inputs
from research.hq_reviews.r30.results.sol_2.bridge import Bridge, ExecutionPin
from research.hq_reviews.r30.results.sol_2.pinned import decode, digest, encode
from research.hq_reviews.r32.results.sol_2 import cases, day, fixtures, pinned


JAN_FIRST = "2020-01-02"
JAN_EMPTY = "2020-01-03"


class DayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pins = pinned.Pins(ROOT)
        cls.pins.verify_modules()
        cls.bridge = Bridge(ROOT)
        cls.prepared = fixtures.prepare(cls.bridge, cls.pins)

    def assertRollback(self, result, pair, through, status, reason):
        self.assertEqual((result.status, result.through, result.committed), (status, through, False))
        self.assertEqual(result.snapshots, pair)
        self.assertIsNone(result.handoff)
        self.assertIn(reason, {row["reason"] for row in result.issues})

    def reply(self, slot, date, data, expected):
        item = self.prepared[slot["signal"], date]
        self.assertEqual(data, item.raw)
        self.assertEqual(expected, item.record["source_sha256"])
        return dict(terms=item.terms, blocked=list(item.blocked))

    def advance(self, date=JAN_FIRST, *, provider=None, quote=None, holdings=None):
        slot, pair, before = cases.before_day(self.bridge, inputs.START, date, holdings)
        doc = self.prepared[inputs.START, date]
        execution = {}
        if date == slot["execution"]:
            window = self.bridge.grid.window(slot["signal"], slot["model"], self.bridge.mode)
            package = inputs.seal_files(window, [], [])
            pin = ExecutionPin(slot["path"], slot["slot"], digest(package.orders), digest(package.packets),
                               digest(package.fills))
            execution = dict(execution=package, execution_pin=pin)
        result = day.advance(self.bridge, slot, date, pair, before, source_day=doc.raw,
                             source_sha256=doc.record["source_sha256"], provider=provider or self.reply,
                             quote=quote or self.unexpected, **execution)
        return result, pair, before

    def unexpected(self, *args):
        self.fail("unexpected_dependent_call")

    def test_exact_published_split_and_empty_session(self):
        self.assertEqual(len(self.prepared), 35)
        self.assertEqual(sum(f.record["example"] == "SHORT" for f in self.prepared.values()), 22)
        self.assertEqual(sum(len(f.blocked) for f in self.prepared.values()), 14)
        empty = self.prepared[inputs.JAN, inputs.FEB]
        self.assertEqual(decode(empty.raw)["events"], [])
        self.assertEqual(digest(empty.raw), empty.record["source_sha256"])

    def test_one_provider_call_with_exact_document_and_copy_of_slot(self):
        calls = []

        def provider(slot, date, raw, expected):
            calls.append((slot["path"], date))
            answer = self.reply(slot, date, raw, expected)
            slot["path"] = "zero"
            return answer

        result, _, _ = self.advance(provider=provider)
        self.assertTrue(result.committed)
        self.assertEqual(calls, [("nominal", JAN_FIRST)])
        self.assertEqual(result.pin.path, "nominal")
        self.assertEqual(result.session_terms, 1)

    def test_tampered_source_and_own_hash_are_refused_pre_provider(self):
        for label in ("source_sha_mismatch", "source_replaced_and_rehashed", "missing_source"):
            with self.subTest(case=label):
                row, result = cases.refusal(self.bridge, self.prepared, label)
                self.assertFalse(result.committed)
                self.assertEqual(row["provider_calls"], 0)
                self.assertEqual(row["queue_before"], row["queue_after"])

    def test_provider_omission_duplicate_and_changed_rate_are_refused(self):
        for label in ("missing_new_term", "duplicate_new_term", "other_terms_date", "other_rate", "provider_refuses"):
            with self.subTest(case=label):
                row, result = cases.refusal(self.bridge, self.prepared, label)
                self.assertFalse(result.committed)
                self.assertEqual(row["provider_calls"], 1)
                self.assertEqual(row["account_before"], row["account_after"])

    def test_valid_empty_and_missing_document_are_distinct(self):
        result, pair, before = self.advance(JAN_EMPTY)
        self.assertTrue(result.committed)
        self.assertEqual((result.session_terms, len(result.events)), (0, 0))
        slot = self.bridge.signals["nominal", "H", inputs.START]
        missing = day.advance(self.bridge, slot, JAN_EMPTY, pair, before, source_day=None, source_sha256=None,
                              provider=self.unexpected, quote=self.unexpected)
        self.assertRollback(missing, pair, JAN_FIRST, "UNKNOWN", "missing_source_document")

    def test_t_alternative_without_published_document_remains_unknown(self):
        date = "2020-10-09"
        slot, pair, pin = cases.before_day(self.bridge, cases.T_SIGNAL, date)
        raw = encode(dict(signal=cases.T_SIGNAL, date=date, events=[]))
        result = day.advance(self.bridge, slot, date, pair, pin, source_day=raw, source_sha256=digest(raw),
                             provider=self.unexpected, quote=self.unexpected)
        self.assertRollback(result, pair, cases.T_DATE, "UNKNOWN", "unlisted_source_session")

    def test_both_june_flags_block_even_at_known_zero(self):
        for label in ("confirmed_mixed_day_stops", "missing_blocked_key"):
            with self.subTest(case=label):
                row, result = cases.refusal(self.bridge, self.prepared, label)
                self.assertEqual((result.status, row["through"]), ("STOP", "2020-06-11"))
                self.assertEqual({(r["security_id"], r["type"]) for r in result.issues
                                  if r.get("source_status") == "STOP"}, set(cases.JUNE_BLOCKED))

    def test_same_bytes_with_other_path_pin_are_refused(self):
        slot, pair, before = cases.before_day(self.bridge, inputs.START, JAN_FIRST)
        swapped = self.bridge.signals["zero", slot["model"], slot["signal"]]
        doc = self.prepared[inputs.START, JAN_FIRST]
        result = day.advance(self.bridge, swapped, JAN_FIRST, pair, before, source_day=doc.raw,
                             source_sha256=doc.record["source_sha256"], provider=self.unexpected, quote=self.unexpected)
        self.assertRollback(result, pair, "UNKNOWN", "STOP", "previous_path_book_slot_or_session")

    def test_successful_terms_do_not_override_unknown_price(self):
        def price(date, security_id):
            return dict(path="nominal", model="H", signal=inputs.START, date=date, security_id=security_id,
                        status="UNKNOWN", source_status="UNKNOWN", reason="fixture_price_missing")

        result, pair, _ = self.advance(holdings={"CUSIP.871829107": 1}, quote=price)
        self.assertRollback(result, pair, inputs.START, "UNKNOWN", "fixture_price_missing")

    def test_partial_committed_response_is_refused(self):
        accepted, prior, _ = self.advance()
        self.assertTrue(accepted.committed)
        half = replace(accepted, snapshots=replace(accepted.snapshots, queue=prior.queue))
        with patch.object(day.rolling, "advance_day", return_value=half):
            rejected, pair, _ = self.advance()
        self.assertRollback(rejected, pair, inputs.START, "STOP", "incomplete_result_pair")

    def test_empty_new_terms_keep_or_pay_a_nonzero_old_right(self):
        with TemporaryDirectory() as work:
            later = fixtures.PhysicalDays(Path(work)/"later", self.prepared, {(inputs.JAN, inputs.FEB)})
            kept, paid = cases.carry(self.bridge, self.prepared, later)
        self.assertEqual((kept["before_right_usd"], kept["after_right_usd"], kept["paid_usd"]), ("1.24", "1.24", "0"))
        self.assertEqual((paid["before_right_usd"], paid["after_right_usd"], paid["paid_usd"]), ("1.23", "0", "1.23"))

    def test_retained_right_still_uses_exact_date_from_locked_queue(self):
        before, pin, slot, package, proof, old = cases.isolated_pair(self.bridge, self.prepared, cases.PAYX, inputs.JAN)
        doc = self.prepared[inputs.JAN, inputs.FEB]
        result = day.advance(self.bridge, slot, inputs.FEB, before, pin, source_day=doc.raw,
                             source_sha256=doc.record["source_sha256"], provider=self.reply, quote=self.unexpected,
                             execution=package, execution_pin=proof)
        self.assertTrue(result.committed)
        right, = decode(result.snapshots.account)["rights"]
        self.assertEqual((right["planned"], ledger.money(right["amount"])), (old.planned, old.amount))


if __name__ == "__main__":
    unittest.main()
