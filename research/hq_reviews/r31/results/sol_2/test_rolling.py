"""Авторские проверки текущих условий, очереди и границы доступа"""

from dataclasses import replace
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger
from research.hq_reviews.r27.results.sol_2 import inputs
from research.hq_reviews.r30.results.sol_2 import bridge as r30
from research.hq_reviews.r30.results.sol_2 import cases as fixture
from research.hq_reviews.r30.results.sol_2.pinned import decode, digest, encode
from research.hq_reviews.r30.results.terra_b.session import step
from research.hq_reviews.r31.results.sol_2 import cases, pinned, rolling
from research.hq_reviews.r31.results.sol_2.source import DayFiles, EventSource, pack


class RollingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pins = pinned.Pins(ROOT)
        cls.bridge = r30.Bridge(ROOT)
        cls.source = EventSource(cls.bridge, cls.pins)

    def assertRollback(self, result, pair, through, status, reason):
        self.assertEqual((result.status, result.through, result.committed), (status, through, False))
        self.assertEqual(result.snapshots, pair)
        self.assertIsNone(result.handoff)
        self.assertIn(reason, {r["reason"] for r in result.issues})
        self.assertTrue(all(r["through"] == through for r in result.issues))

    def terminal(self, change=None, *, source_hash=None, shares=3, handler=step):
        slot, pair, before = cases.terminal_input(self.bridge, shares)
        raw, expected = self.source.document(slot["signal"], cases.END)
        if change is not None:
            doc = decode(raw)
            change(doc)
            raw = encode(doc)
            expected = digest(raw)
        out = rolling.advance_day(self.bridge, slot, cases.END, pair, before, test_only=True, source_terms=raw,
                                  source_sha256=source_hash if source_hash is not None else expected,
                                  quote=fixture.quote_for(slot), handle_day=handler)
        return out, pair

    def test_exact_external_day_pin_required(self):
        result, pair = self.terminal(source_hash="0"*64)
        self.assertRollback(result, pair, cases.BEFORE_END, "STOP", "session_terms_sha256_mismatch")
        result, pair = self.terminal(source_hash="")
        self.assertRollback(result, pair, cases.BEFORE_END, "UNKNOWN", "unproved_session_terms_sha256")

    def test_future_origin_and_unavailable_source_cannot_enter_ledger(self):
        result, pair = self.terminal(lambda doc: doc["terms"][0].update(origin="2020-12-31"))
        self.assertRollback(result, pair, cases.BEFORE_END, "STOP", "origin_term_key_or_known_date")
        result, pair = self.terminal(lambda doc: doc["terms"][0].update(known_on="2020-12-31"))
        self.assertRollback(result, pair, cases.BEFORE_END, "UNKNOWN", "origin_term_not_yet_available")

    def test_duplicate_and_incomplete_terms_are_refused(self):
        result, pair = self.terminal(lambda doc: doc["terms"].append(dict(doc["terms"][0])))
        self.assertRollback(result, pair, cases.BEFORE_END, "STOP", "duplicate_session_origin_term")
        result, pair = self.terminal(lambda doc: doc.update(complete=False))
        self.assertRollback(result, pair, cases.BEFORE_END, "UNKNOWN", "unproved_session_term_completeness")

    def test_missing_current_term_is_not_learned_from_response(self):
        result, pair = self.terminal(lambda doc: doc["terms"].clear())
        self.assertRollback(result, pair, cases.BEFORE_END, "UNKNOWN", "unpaired_or_unproved_event_terms")
        self.assertEqual(result.session_terms, 0)

    def test_zero_amount_does_not_prove_a_changed_rate(self):
        def rehashed_reply(*args, **kwargs):
            reply = step(*args, **kwargs)
            record = reply["result"]
            term, = record["event_terms"]
            term["per_share"] = "0.91"
            queue = decode(record["checkpoint"])
            right, = queue["ledger_state"]["rights"]
            self.assertEqual(right["amount_usd"], "0")
            right["per_share_usd"] = term["per_share"]
            for entry in right["source_signature"]:
                if entry[0] in ("per_share_usd", "raw_cash_usd"):
                    entry[1] = term["per_share"]
            updated = encode(queue)
            record.update(checkpoint=updated, checkpoint_sha256=digest(updated))
            return reply

        result, pair = self.terminal(shares=0, handler=rehashed_reply)
        self.assertRollback(result, pair, cases.BEFORE_END, "STOP", "rate_or_date_differs_from_origin")

    def test_unknown_rate_is_preserved_even_for_zero_shares(self):
        record, result = cases.unknown_rate(self.bridge, self.source)
        self.assertEqual(record["right_amount_usd"], "UNKNOWN")
        self.assertEqual(record["account_before"], record["account_after"])
        self.assertEqual(record["queue_before"], record["queue_after"])
        self.assertEqual(result.through, cases.BEFORE_END)

    def test_open_right_is_carried_and_paid_in_next_month(self):
        (jan, feb), example, _ = cases.month_boundary(self.bridge, self.source)
        self.assertEqual(jan.valuation.rights, ledger.money("1.23"))
        self.assertEqual(jan.valuation.settled, ledger.money("100000"))
        self.assertEqual(jan.handoff.previous["inventory_sha256"], digest(jan.handoff.inventory))
        self.assertEqual(feb.valuation.settled, ledger.money("100001.23"))
        self.assertEqual(feb.session_terms, 0)
        self.assertEqual(example["paid_on"], inputs.FEB)

    def test_missing_prior_right_refused_before_current_day_terms_or_callbacks(self):
        (jan, _), _, _ = cases.month_boundary(self.bridge, self.source)
        queue = decode(jan.snapshots.queue)
        queue["ledger_state"]["rights"] = [r for r in queue["ledger_state"]["rights"] if r["security_id"] != cases.VZ]
        changed = replace(jan.snapshots, queue=encode(queue))
        repin = replace(jan.pin, queue_sha256=digest(changed.queue))
        called = []

        def unexpected(*args, **kwargs):
            called.append(True)
            raise ValueError("unapproved_dependent_input")

        slot = self.bridge.signals["nominal", "H", inputs.JAN]
        out = rolling.advance_day(self.bridge, slot, inputs.FEB, changed, repin, test_only=True,
                                  source_terms=None, source_sha256=None, quote=unexpected, handle_day=unexpected)
        self.assertRollback(out, None, inputs.JAN, "STOP", "open_right_missing_from_account_or_queue")
        self.assertFalse(called)

    def test_lost_right_in_response_rolls_back_both(self):
        (jan, _), _, _ = cases.month_boundary(self.bridge, self.source)
        record, out = cases.lost_old_right(self.bridge, self.source, jan)
        self.assertRollback(out, jan.snapshots, inputs.JAN, "STOP", "queue_right_disappeared_or_unproved")
        self.assertEqual(record["account_before"], record["account_after"])
        self.assertEqual(record["queue_before"], record["queue_after"])

    def test_after_end_due_date_remains_right_and_cannot_trigger_an_extra_session(self):
        record, out = cases.last_day(self.bridge, self.source)
        self.assertEqual((record["planned"], record["paid_usd"], out.valuation.rights),
                         ("2021-01-14", "0", ledger.money("0.945")))
        self.assertIsNone(out.handoff)
        slot = self.bridge.signals["nominal", "H", "2020-11-30"]
        rejected = rolling.advance_day(self.bridge, slot, "2020-12-31", out.snapshots, out.pin,
                                       test_only=True, source_terms=None, source_sha256=None, quote=fixture.quote_for(slot))
        self.assertRollback(rejected, None, cases.END, "STOP", "session_outside_slot")

    def test_test_only_packet_cannot_be_applied_to_archival_account(self):
        slot = self.bridge.signals["nominal", "H", "2020-11-30"]
        raw, _ = self.source.document(slot["signal"], cases.END)
        test = pack(slot["signal"], cases.END, decode(raw)["terms"], scope="TEST_ONLY")
        queue = self.bridge.bundle.fixtures.empty_before(self.bridge.bundle.catalog, "H", slot["signal"], cases.END)[0]
        doc = decode(queue)
        doc["scope"] = "ARCHIVE"
        initial = ledger.initial("H", cases.BEFORE_END, self.bridge.mode, "100000", {})
        pair, pin, _ = r30.seal_pair(slot, initial, encode(doc))
        result = rolling.advance_day(self.bridge, slot, cases.END, pair, pin, source_terms=test, source_sha256=digest(test),
                                     quote=fixture.quote_for(slot))
        self.assertRollback(result, pair, cases.BEFORE_END, "STOP", "session_terms_context_or_shape")

    def test_later_source_file_is_physically_deleted_and_current_bytes_are_identical(self):
        january = (inputs.START, inputs.JAN)
        february = (inputs.JAN, "2020-02-06")
        with TemporaryDirectory() as work:
            day_files = DayFiles(Path(work)/"days", self.source, (january, february))
            first = day_files.read(*january)
            self.assertEqual(day_files.remove_after(inputs.JAN), (1, 2))
            self.assertFalse(day_files.path(february).exists())
            self.assertEqual(day_files.read(*january), first)


if __name__ == "__main__":
    unittest.main()
