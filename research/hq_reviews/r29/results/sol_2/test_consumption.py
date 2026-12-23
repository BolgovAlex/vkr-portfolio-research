"""Авторские проверки общего контракта на границах одного окна"""

from dataclasses import replace
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger
from research.hq_reviews.r29.results.sol_2 import verification
from research.hq_reviews.r29.results.sol_2.consumption import SKIP
from research.hq_reviews.r29.results.sol_2.fixtures import DTE, JUNE, MARCH, MRK, PFE_DAY, VRSK, encode, event, sha


class ConsumerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.book = verification.FixtureBook(ROOT)

    def june(self, *, path="nominal", through=JUNE, positive_mrk=False):
        return self.book.sample("2020-05-29", through, path=path, positive_mrk=positive_mrk)

    def assertStopped(self, result, asof="2020-06-11", status="STOP"):
        self.assertEqual(result.status, status)
        self.assertIsNone(result.checkpoint)
        self.assertIsNone(result.checkpoint_sha256)
        self.assertIsNone(result.handoff)
        self.assertEqual(result.last_valuation.date, asof)

    def test_june_applies_only_old_rules_to_ordinary_event(self):
        sample = self.june()
        result = sample.run()
        self.assertEqual(result.status, "CONDITIONAL")
        self.assertEqual({row["security_id"] for row in result.conditions}, {DTE, MRK})
        self.assertTrue(all(row["source_status"] == "STOP" and row["applied"] for row in result.conditions))
        right, = result.checkpoint["rights"]
        self.assertEqual((right["security_id"], ledger.money(right["amount"])), (VRSK, ledger.money("1.89")))
        self.assertIn((JUNE, VRSK), sample.prices_seen)
        self.assertNotIn((JUNE, MRK), sample.prices_seen)

    def test_producer_cannot_self_admit(self):
        sample = self.june()
        self.assertStopped(sample.run(resolve=False))
        self.assertFalse(sample.verifier.calls)
        sample = self.june()
        sample.frames[JUNE]["source_completeness"] = "UNKNOWN_REAL_WORLD_COMPLETENESS"
        result = sample.run()
        self.assertStopped(result)
        self.assertEqual({r["reason"] for r in result.conditions}, {"terra_b_scope_not_synthetic"})
        self.assertFalse(sample.verifier.calls)

    def test_one_missing_resolution_never_partially_commits(self):
        sample = self.june()
        def partial(*args):
            return [r for r in sample.verifier(*args) if r["security_id"] == DTE]

        result = sample.run(resolve=partial)
        self.assertStopped(result)
        reason = {r["security_id"]: (r["action_status"], r["applied"]) for r in result.conditions}
        self.assertEqual(reason, {DTE: ("CONDITIONAL", False), MRK: ("STOP", False)})
        self.assertIn("missing_condition_resolution", {r["reason"] for r in result.issues})

    def test_expected_keys_are_independent_of_both_suppliers(self):
        for change in ("missing_native", "duplicate_native", "duplicate_resolution", "foreign_resolution"):
            with self.subTest(change=change):
                sample = self.june()
                raw = sample.frames[JUNE]["conditions"]
                if change == "missing_native":
                    raw.pop()
                if change == "duplicate_native":
                    raw.append(dict(raw[0]))

                def verify(*args):
                    rows = sample.verifier(*args)
                    if change == "duplicate_resolution":
                        return [*rows, dict(rows[0])]
                    if change == "foreign_resolution":
                        return [rows[0], dict(rows[1], model="B")]
                    return rows

                result = sample.run(resolve=verify)
                self.assertStopped(result)
                self.assertEqual({row["security_id"] for row in result.conditions}, {DTE, MRK})
                self.assertTrue(all(row["action_status"] == "STOP" for row in result.conditions))

    def test_queue_previous_session_and_evidence_hash_before_resolver(self):
        for change in ("queue", "previous", "payload"):
            with self.subTest(change=change):
                sample = self.june()
                if change == "queue":
                    sample.frames[JUNE]["conditions"][0]["queue_sha256"] = "0"*64
                if change == "previous":
                    sample.frames[JUNE]["conditions"][0]["asof"] = "2020-06-10"
                if change == "payload":
                    sample.proofs[JUNE] += b"\n"
                result = sample.run()
                self.assertStopped(result)
                self.assertFalse(sample.verifier.calls)

    def test_path_checked_before_and_after_verifying(self):
        nominal, zero = self.june(), self.june(path="zero")
        self.assertEqual(nominal.pins[JUNE].queue_sha256, zero.pins[JUNE].queue_sha256)
        self.assertStopped(zero.run(proofs=nominal.proofs, pins=nominal.pins))
        self.assertFalse(zero.verifier.calls)
        relabel = {JUNE: replace(nominal.pins[JUNE], path="zero")}
        self.assertStopped(zero.run(proofs=nominal.proofs, pins=relabel))
        self.assertEqual(zero.verifier.calls, [JUNE])

        def wrong_path(*args):
            return [dict(row, path="nominal") for row in zero.verifier(*args)]

        result = zero.run(resolve=wrong_path)
        self.assertStopped(result)
        self.assertEqual({row["reason"] for row in result.conditions}, {"resolved_path_source_or_queue_mismatch"})
        self.assertEqual(zero.run().status, "CONDITIONAL")

    def test_resolver_cannot_remove_ordinary_event(self):
        sample = self.june()

        def attempts_edit(root, slot, before, result, evidence, digest):
            output = sample.verifier(root, slot, before, result, evidence, digest)
            result["events"].clear()
            result["event_terms"].clear()
            slot["path"] = "zero"
            return output

        result = sample.run(resolve=attempts_edit)
        self.assertEqual(result.status, "CONDITIONAL")
        self.assertEqual(result.path, "nominal")
        self.assertEqual(result.last_valuation.rights, ledger.money("1.89"))

    def test_required_price_kept_and_stops_before_later_session(self):
        sample = self.june(through="2020-06-15")
        sample.missing_prices.add((JUNE, VRSK))
        self.assertStopped(sample.run(), status="UNKNOWN")
        self.assertEqual(sample.events_seen[-1], JUNE)
        self.assertEqual(max(day for day, _ in sample.prices_seen), JUNE)
        baseline = self.june(through="2020-06-15")
        baseline.missing_prices.add((JUNE, VRSK))
        result = baseline.run(synthetic=False)
        self.assertStopped(result)
        self.assertEqual({(r["security_id"], r["status"]) for r in result.issues},
                         {(DTE, "STOP"), (MRK, "STOP"), (VRSK, "UNKNOWN")})
        self.assertEqual(baseline.events_seen[-1], JUNE)

    def test_positive_account_and_new_entitlement_conflict(self):
        sample = self.june(positive_mrk=True)
        sample.missing_prices.add((JUNE, MRK))
        result = sample.run()
        self.assertStopped(result)
        reasons = {r["reason"] for r in result.issues}
        self.assertTrue({"account_pretrade_quantity_not_zero", "fixture_required_price_missing"} <= reasons)
        sample = self.june()
        row, term = event(sample.window, JUNE, DTE, ledger.ENTITLEMENT, JUNE, "0", "2020-07-15", "1")
        sample.frames[JUNE]["events"].append(row)
        sample.frames[JUNE]["event_terms"].append(term)
        result = sample.run()
        self.assertStopped(result)
        self.assertIn("conditional_conflicts_with_new_entitlement", {r["reason"] for r in result.issues})

    def test_old_right_is_paid_or_blocks_if_payment_is_missing(self):
        sample = self.book.sample("2020-02-28", MARCH, old_right=True)
        accepted = sample.run()
        self.assertEqual(accepted.status, "CONDITIONAL")
        self.assertEqual(accepted.last_valuation.settled, ledger.money("100000.5"))
        sample.frames[MARCH]["events"], sample.frames[MARCH]["event_terms"] = [], []
        missing = sample.run()
        self.assertStopped(missing, asof="2020-03-12", status="UNKNOWN")
        self.assertEqual(missing.last_valuation.rights, ledger.money("0.5"))
        self.assertIn("unproved_due_payment", {r["reason"] for r in missing.issues})

    def test_unknown_position_and_pfe_cannot_be_waived(self):
        sample = self.june()
        doc = json.loads(sample.proofs[JUNE])
        doc["positions_by_key"][MRK]["quantities"][JUNE] = None
        evidence = encode(doc)
        result = sample.run(proofs={JUNE: evidence}, pins={JUNE: replace(sample.pins[JUNE],
                                                                          evidence_sha256=sha(evidence))})
        self.assertStopped(result)
        self.assertIn("unproved_zero_position", {r["reason"] for r in result.conditions})
        basis = self.book.sample("2020-10-30", PFE_DAY)

        def tries_to_waive_basis(*args):
            return [dict(row, action_status="CONDITIONAL", action=SKIP) for row in basis.verifier(*args)]

        result = basis.run(resolve=tries_to_waive_basis)
        self.assertStopped(result, asof="2020-11-16")
        self.assertEqual(result.conditions[-1]["reason"], "invalid_conditional_accrual")

    def test_unanchored_slot_and_bad_packet_fail_before_reading_sessions(self):
        sample = self.june()
        altered = dict(sample.slot, previous_slot="999")
        self.assertEqual(sample.run(slot=altered).status, "STOP")
        self.assertFalse(sample.events_seen or sample.prices_seen or sample.verifier.calls)
        sample.files = replace(sample.files, orders=sample.files.orders + b"\n")
        self.assertEqual(sample.run().status, "STOP")
        self.assertFalse(sample.events_seen or sample.prices_seen or sample.verifier.calls)


if __name__ == "__main__":
    unittest.main()
