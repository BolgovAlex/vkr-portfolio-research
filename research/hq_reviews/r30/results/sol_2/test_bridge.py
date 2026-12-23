"""Авторские проверки передачи одного дня и двух снимков"""

from dataclasses import replace
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger
from research.hq_reviews.r27.results.sol_2 import window as r27
from research.hq_reviews.r29.results.terra_b import conditions
from research.hq_reviews.r30.results.sol_2 import cases
from research.hq_reviews.r30.results.sol_2.bridge import DAY_FIELDS, Bridge, seal_pair
from research.hq_reviews.r30.results.sol_2.pinned import decode, digest, encode


class BridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bridge = Bridge(ROOT)
        cls.june = cases.June(cls.bridge)

    def assertRollback(self, out, before, previous, status="STOP"):
        self.assertEqual((out.status, out.through, out.committed), (status, previous, False))
        self.assertEqual(out.snapshots, before)
        self.assertIsNone(out.handoff)
        self.assertFalse(any(row["applied"] for row in out.conditions))

    def reasons(self, out):
        return {r["reason"] for r in out.issues}

    def test_sent_day_uses_full_prior_hashes_and_pretrade_positions(self):
        sample = cases.Sale(self.bridge)
        emitted = []

        def handler(root, slot, raw, expected, queue, positions, phase, *, synthetic=False):
            doc = decode(raw)
            self.assertEqual(set(doc), DAY_FIELDS)
            self.assertEqual(doc["slot"], sample.slot)
            self.assertEqual(doc["previous_date"], "2019-12-31")
            self.assertEqual(doc["account_sha256"], digest(sample.start.account))
            self.assertEqual(doc["queue_sha256"], digest(sample.start.queue))
            self.assertEqual(doc["queue_sha256"], digest(queue))
            self.assertEqual(doc["phase_sha256"], digest(phase))
            self.assertEqual(doc["positions_sha256"], digest(positions))
            self.assertEqual(digest(raw), expected)
            self.assertEqual(encode(doc), raw)
            quantities = decode(positions)["positions"]
            self.assertEqual(quantities[cases.SYY]["quantity"], 3)
            self.assertTrue(set(self.bridge.bundle.catalog.universe[sample.slot["signal"]]) <= quantities.keys())
            self.assertTrue(any(row["quantity"] == 0 for row in quantities.values()))
            emitted.append(raw)
            return sample.handler(root, slot, raw, expected, queue, positions, phase, synthetic=synthetic)

        out = sample.advance(cases.SALE_DAY, sample.start, sample.prior, handler=handler,
                             files=sample.files, pin=sample.pin)
        self.assertTrue(out.committed, out.issues)
        self.assertEqual(emitted, [out.day])
        self.assertEqual(out.pin.account_sha256, digest(out.snapshots.account))
        self.assertEqual(out.pin.queue_sha256, digest(out.snapshots.queue))

    def test_sold_position_accrues_and_reject_is_posted(self):
        sample = cases.Sale(self.bridge)
        out = sample.sale()
        state = decode(out.snapshots.account)
        self.assertFalse(state["positions"])
        self.assertEqual(len(state["applied_orders"]), 2)
        self.assertEqual(out.valuation.rights, ledger.money("1.35"))
        self.assertEqual(out.valuation.unsettled, ledger.money("299.91"))
        self.assertEqual(sample.sale().pin, out.pin)

    def test_missing_reject_prevents_phase_certification(self):
        sample = cases.Sale(self.bridge)
        rows = r27.csv_rows(sample.files.fills, r27.FILL_FIELDS)
        raw = r27.encode_csv(r27.FILL_FIELDS, [r for r in rows if r["archived_fill"] != "0"])
        called = []

        def poison(*args, **kwargs):
            called.append("read")
            raise AssertionError("unapproved_dependent_input")

        out = sample.advance(cases.SALE_DAY, sample.start, sample.prior, handler=poison, quote=poison,
                             files=replace(sample.files, fills=raw), pin=replace(sample.pin, fills_sha256=digest(raw)))
        self.assertRollback(out, sample.start, "2019-12-31", "UNKNOWN")
        self.assertIn("missing_fill", self.reasons(out))
        self.assertFalse(called)

    def test_some_outcomes_unknown_and_wrong_fee_are_refused(self):
        sample = cases.Sale(self.bridge)
        for field, value, status, reason in (
            ("archived_fill", "UNKNOWN", "UNKNOWN", "unproved_or_invalid_fill_amount"),
            ("commission_usd", "0", "STOP", "invalid_fill_or_reject"),
        ):
            with self.subTest(field=field):
                rows = r27.csv_rows(sample.files.fills, r27.FILL_FIELDS)
                sold, = [r for r in rows if r["security_id"] == cases.SYY]
                sold[field] = value
                raw = r27.encode_csv(r27.FILL_FIELDS, rows)
                out = sample.advance(cases.SALE_DAY, sample.start, sample.prior,
                                     files=replace(sample.files, fills=raw), pin=replace(sample.pin, fills_sha256=digest(raw)))
                self.assertRollback(out, sample.start, "2019-12-31", status)
                self.assertIn(reason, self.reasons(out))
                self.assertIsNone(out.day)

    def test_schedule_proves_empty_phase_after_execution(self):
        sample = cases.Sale(self.bridge)
        sold = sample.sale()
        out = sample.advance(cases.AFTER_SALE, sold.snapshots, sold.pin)
        self.assertTrue(out.committed, out.issues)
        self.assertFalse(out.outcomes)
        self.assertEqual(out.valuation.rights, sold.valuation.rights)
        self.assertNotEqual(out.pin.account_sha256, sold.pin.account_sha256)
        self.assertNotEqual(out.pin.queue_sha256, sold.pin.queue_sha256)
        refused = sample.advance(cases.AFTER_SALE, sold.snapshots, sold.pin, files=sample.files, pin=sample.pin)
        self.assertRollback(refused, sold.snapshots, cases.SALE_DAY)
        self.assertIn("outcomes_on_nonexecution_day", self.reasons(refused))

    def test_old_right_removed_or_rewritten_rolls_back_both(self):
        sample = cases.Sale(self.bridge)
        sold = sample.sale()
        missing = sample.advance(cases.AFTER_SALE, sold.snapshots, sold.pin, handler=sample.losing_right)
        self.assertRollback(missing, sold.snapshots, cases.SALE_DAY)
        self.assertIn("queue_right_disappeared_or_unproved", self.reasons(missing))

        def rewrite(*args, **kwargs):
            response = sample.handler(*args, **kwargs)
            doc = decode(response["result"]["checkpoint"])
            old, = doc["ledger_state"]["rights"]
            old.update(amount_usd="1.8", quantity_before=4)
            old["lots"][0].update(amount_usd="1.8", quantity=4)
            changed = encode(doc)
            response["result"].update(checkpoint=changed, checkpoint_sha256=digest(changed))
            return response

        changed = sample.advance(cases.AFTER_SALE, sold.snapshots, sold.pin, handler=rewrite)
        self.assertRollback(changed, sold.snapshots, cases.SALE_DAY)
        self.assertIn("old_queue_right_changed", self.reasons(changed))

    def test_incoming_missing_right_stops_before_market(self):
        sample = cases.Sale(self.bridge)
        sold = sample.sale()
        state = ledger.restore(decode(sold.snapshots.account), self.bridge.calendar)
        mismatched, pin, _ = seal_pair(sample.slot, replace(state, rights=()), sold.snapshots.queue)
        called = []
        out = sample.advance(cases.AFTER_SALE, mismatched, pin, handler=lambda *a, **k: called.append("handler"),
                             quote=lambda *a: called.append("quote"))
        self.assertRollback(out, None, cases.SALE_DAY)
        self.assertIn("open_right_missing_from_account_or_queue", self.reasons(out))
        self.assertFalse(called)

    def test_other_path_quote_and_execution_are_blocked(self):
        sample = cases.Sale(self.bridge)
        slot = dict(sample.slot, path="zero")
        out = sample.advance(cases.SALE_DAY, sample.start, sample.prior, files=sample.files, pin=sample.pin,
                             quote=cases.quote_for(slot, "100"))
        self.assertRollback(out, sample.start, "2019-12-31")
        self.assertIn("quote_path_or_model_mismatch", self.reasons(out))
        out = sample.advance(cases.SALE_DAY, sample.start, sample.prior, files=sample.files,
                             pin=replace(sample.pin, path="zero"))
        self.assertRollback(out, sample.start, "2019-12-31")
        self.assertIn("execution_path_or_slot", self.reasons(out))

    def test_prior_pin_from_other_path_rejected_before_handler(self):
        out, _, _, calls = self.june.run("wrong_path")
        self.assertRollback(out, None, cases.JUNE_PRIOR)
        self.assertFalse(calls)
        out, before, _, _ = self.june.run("copied_evidence")
        self.assertRollback(out, before, cases.JUNE_PRIOR)
        self.assertIn("evidence_day_phase_or_queue_mismatch", self.reasons(out))

    def test_same_proof_for_other_position_or_missing_required_price(self):
        accepted, _, _, _ = self.june.run("matched")
        self.assertEqual(accepted.valuation.rights, ledger.money("0.81"))
        self.assertTrue(all(r["applied"] and r["source_status"] == "STOP" for r in accepted.conditions))
        other, before, _, _ = self.june.run("other_quantity")
        self.assertRollback(other, before, cases.JUNE_PRIOR)
        self.assertIn("evidence_pretrade_positions_mismatch", self.reasons(other))
        site, before, _, _ = self.june.run("unknown_price")
        self.assertRollback(site, before, cases.JUNE_PRIOR, "UNKNOWN")
        self.assertIn("required_fixture_close_unproved", self.reasons(site))

    def test_resolved_result_digest_and_ordinary_events_are_bound(self):
        def wrong_digest(*args):
            return [dict(row, result_sha256="0"*64) for row in conditions.resolve(*args)]

        out, before, _, _ = self.june.run("matched", resolve=wrong_digest)
        self.assertRollback(out, before, cases.JUNE_PRIOR)
        self.assertIn("resolved_result_hash_mismatch", self.reasons(out))

        def without_vrsk(result):
            result["events"].clear()
            result["event_terms"].clear()

        out, before, _, _ = self.june.run("matched", alter_result=without_vrsk)
        self.assertRollback(out, before, cases.JUNE_PRIOR)
        self.assertTrue({"r28_result_mismatch", "missing_anchored_entitlement"} <= self.reasons(out))

    def test_repeat_and_tampered_prior_cannot_advance(self):
        sample = cases.Sale(self.bridge)
        sold = sample.sale()
        out = sample.advance(cases.SALE_DAY, sold.snapshots, sold.pin, files=sample.files, pin=sample.pin)
        self.assertRollback(out, None, cases.SALE_DAY)
        self.assertIn("previous_path_book_slot_or_session", self.reasons(out))
        queue = replace(sold.snapshots, queue=sold.snapshots.queue + b" ")
        out = sample.advance(cases.AFTER_SALE, queue, sold.pin)
        self.assertRollback(out, None, cases.SALE_DAY)
        self.assertIn("queue_sha256_mismatch", self.reasons(out))


if __name__ == "__main__":
    unittest.main()
