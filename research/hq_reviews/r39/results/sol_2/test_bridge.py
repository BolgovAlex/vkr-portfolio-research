"""Авторские проверки трех режимов, ключей и сохранности исходных снимков"""

from dataclasses import replace
from decimal import Decimal
from pathlib import Path
import sys
import tempfile
import unittest

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r39.results.sol_2 import run


class BridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = run.inputs.ROOT
        run.verify_inputs(cls.root)
        cls.schedule = run.build_schedule(cls.root)
        cls.anchor = run._calendar_row(cls.root)
        cls.key = cls.anchor["security_id"], cls.anchor["origin"]

    def test_strict_keeps_stop_even_for_zero_and_marks_later_values_unknown(self):
        rows = run.bridge(self.root, self.schedule, "STRICT")
        self.assertEqual([row["model"] for row in rows], ["H", "B", "M"])
        self.assertEqual([row["claim_usd"] for row in rows], ["68.25", "0", "64.35"])
        self.assertEqual([row["rights_before_usd"] for row in rows], ["86.3", "23.75", "82.4"])
        self.assertEqual([row["cash_before_usd"] for row in rows], ["40585.412347", "53975.476018", "40540.464605"])
        for row in rows:
            self.assertEqual(tuple(row), run.FIELDS)
            self.assertEqual(row["status"], "STOP")
            self.assertTrue(all(row[field] == "UNKNOWN" for field in run.AFTER_FIELDS))

    def test_keep_holds_the_full_claim_and_grants_no_cash(self):
        for row in run.bridge(self.root, self.schedule, "KEEP"):
            self.assertEqual(row["status"], "CONDITIONAL")
            self.assertEqual(row["rights_after_usd"], row["rights_before_usd"])
            self.assertEqual(row["cash_after_usd"], row["cash_before_usd"])
            self.assertEqual((row["spendable_delta_today_usd"], row["spendable_delta_next_usd"], row["nav_delta_usd"]),
                             ("0", "0", "0"))

    def test_plan_close_reclassifies_only_the_claim_and_releases_at_next_open(self):
        rows = run.bridge(self.root, self.schedule, "PLAN_CLOSE")
        self.assertEqual([row["cash_after_usd"] for row in rows], ["40653.662347", "53975.476018", "40604.814605"])
        self.assertEqual([row["rights_after_usd"] for row in rows], ["18.05", "23.75", "18.05"])
        for row in rows:
            self.assertEqual(row["status"], "CONDITIONAL")
            cash_delta = Decimal(row["cash_after_usd"]) - Decimal(row["cash_before_usd"])
            rights_delta = Decimal(row["rights_after_usd"]) - Decimal(row["rights_before_usd"])
            self.assertEqual(cash_delta, Decimal(row["claim_usd"]))
            self.assertEqual(rights_delta, -cash_delta)
            self.assertEqual((row["spendable_delta_today_usd"], row["spendable_delta_next_usd"], row["nav_delta_usd"]),
                             ("0", row["claim_usd"], "0"))

    def test_zero_claim_is_closed_only_in_plan_close_and_other_rights_survive(self):
        for model in run.inputs.MODELS:
            with self.subTest(model=model):
                before = run._opening(self.root, model, self.anchor)
                claim = next(right for right in before.rights if right.key == self.key)
                kept = run._conditional(before, self.key, claim.amount, "KEEP")
                after = run._conditional(before, self.key, claim.amount, "PLAN_CLOSE")
                self.assertIsNot(kept, before)
                self.assertEqual(kept, before)
                self.assertEqual(after.rights, tuple(r for r in before.rights if r.key != self.key))
                self.assertEqual(after.closed_keys, before.closed_keys | {self.key})
                self.assertNotIn(self.key, before.closed_keys)
                self.assertIn(claim, before.rights)
                if model == "B":
                    self.assertEqual((claim.amount, after.cash, after.rights_total),
                                     (0, before.cash, before.rights_total))

    def test_repeated_application_in_same_conditional_copy_is_refused_even_for_zero(self):
        for model in run.inputs.MODELS:
            with self.subTest(model=model):
                before = run._opening(self.root, model, self.anchor)
                amount = run.ledger.money(self.anchor[model])
                closed = run._conditional(before, self.key, amount, "PLAN_CLOSE")
                with self.assertRaisesRegex(run.Refusal, "repeated_claim_close"):
                    run._conditional(closed, self.key, amount, "PLAN_CLOSE")
                self.assertEqual(closed.cash, before.cash + amount)
                self.assertEqual(closed.next_open_delta, amount)

    def test_missing_b_key_is_not_a_zero_right(self):
        without_b = [row for row in self.schedule if row["model"] != "B"]
        with self.assertRaisesRegex(run.Refusal, "missing_schedule_key"):
            run.bridge(self.root, without_b, "PLAN_CLOSE")
        before = run._opening(self.root, "B", self.anchor)
        missing_right = replace(before, rights=tuple(row for row in before.rights if row.key != self.key))
        with self.assertRaisesRegex(run.Refusal, "missing_or_wrong_open_claim"):
            run._conditional(missing_right, self.key, run.ledger.ZERO, "PLAN_CLOSE")

    def test_duplicate_schedule_key_is_refused_even_for_zero(self):
        duplicate = [*self.schedule, dict(self.schedule[1])]
        with self.assertRaisesRegex(run.Refusal, "duplicate_schedule_key"):
            run.bridge(self.root, duplicate, "PLAN_CLOSE")

    def test_schedule_order_is_irrelevant_and_equal_decimal_amounts_are_accepted(self):
        equivalent = [dict(row) for row in reversed(self.schedule)]
        equivalent[1]["claim_usd"] = "0.00"
        self.assertEqual(run.bridge(self.root, equivalent, "PLAN_CLOSE"),
                         run.bridge(self.root, self.schedule, "PLAN_CLOSE"))

    def test_conflicting_schedule_keys_dates_and_amounts_are_refused(self):
        cases = {
            "security_id": ("CUSIP.25746U109", "schedule_right_key"),
            "origin": ("2020-02-07", "schedule_right_key"),
            "planned_date": ("2020-03-02", "schedule_dates"),
            "session": ("2020-03-03", "schedule_dates"),
            "claim_usd": ("0", "schedule_amount_mismatch"),
            "actual_credit": ("PAID", "schedule_actual_status"),
            "actual_available": ("YES", "schedule_actual_status"),
        }
        for field, (wrong, reason) in cases.items():
            with self.subTest(field=field):
                schedule = [self.schedule[0] | {field: wrong}, *self.schedule[1:]]
                with self.assertRaisesRegex(run.Refusal, reason):
                    run.bridge(self.root, schedule, "KEEP")

    def test_unknown_amount_preserves_unknown_and_bad_amount_is_stop(self):
        for amount, status, reason in (("UNKNOWN", "UNKNOWN", "claim_amount_unknown"),
                                       ("", "STOP", "invalid_claim_amount"), ("$0", "STOP", "invalid_claim_amount"),
                                       ("-0.01", "STOP", "invalid_claim_amount"), (0, "STOP", "schedule_fields")):
            with self.subTest(amount=amount):
                rows = [self.schedule[0], self.schedule[1] | {"claim_usd": amount}, self.schedule[2]]
                with self.assertRaisesRegex(run.Refusal, reason) as error:
                    run.bridge(self.root, rows, "PLAN_CLOSE")
                self.assertEqual(error.exception.status, status)

    def test_source_pairs_and_schedule_are_unchanged(self):
        files = [self.root / run.inputs.R34 / f"{model}.{name}.json"
                 for model in run.inputs.MODELS for name in ("account", "queue")]
        files.append(self.root / run.BETWEEN)
        before = {path: path.read_bytes() for path in files}
        schedule = [dict(row) for row in self.schedule]
        for mode in run.MODES:
            run.bridge(self.root, schedule, mode)
        self.assertEqual(schedule, self.schedule)
        self.assertEqual({path: path.read_bytes() for path in files}, before)

    def test_changed_source_byte_refuses_before_arithmetic(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            data = self.root / run.BETWEEN
            destination = folder / run.BETWEEN
            destination.parent.mkdir(parents=True)
            destination.write_bytes(data.read_bytes() + b"\n")
            with self.assertRaisesRegex(run.Refusal, "input_hash") as error:
                run.bridge(folder, self.schedule, "PLAN_CLOSE")
            self.assertEqual(error.exception.status, "STOP")


if __name__ == "__main__":
    unittest.main()
