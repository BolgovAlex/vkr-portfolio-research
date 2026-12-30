from copy import deepcopy
from pathlib import Path
from unittest import TestCase

from api import ISSUE, ORIGIN, terms
from run import (
    ARCHIVE_POST, BEFORE, END, NEXT_SESSION, NOV_CLOSE, OCT_CLOSE,
    compare, income_module, load_inputs, projection,
)
from test_api import fictional_release


REPO = Path(__file__).resolve().parents[5]


class IncomeTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.income = income_module()
        cls.inputs = load_inputs(REPO)
        cls.previous = cls.inputs["patches"]

    def test_unchanged_documented_flows_all_dates(self):
        snapshots, daily = compare(self.income, self.inputs, terms(self.previous, []))
        self.assertEqual((len(snapshots), len(daily)), (42, 759))
        self.assertTrue(all(not row["changed"] for row in daily))
        self.assertIn(END, {row["date"] for row in daily if row["model"] == "M"})

    def test_three_known_lots_with_unknown_t_and_known_other_rights(self):
        for model, prior, other in (("H", 166, 130872500), ("B", 208, 209800000), ("M", 167, 126097500)):
            with self.subTest(book=model):
                flows, key = projection(self.income, self.inputs, model, OCT_CLOSE, self.previous)
                self.assertEqual(key["prior"], prior)
                self.assertIsNone(key["accrued_micro"])
                self.assertIsNone(key["settlement_date"])
                self.assertIsNone(key["observed_paid_micro"])
                self.assertEqual(flows[-1]["known_rights_micro"], other)
                self.assertTrue(flows[-1]["rights_unknown"])
                self.assertFalse(flows[-1]["cash_unknown"])

    def test_archive_payment_is_revealed_only_on_date_and_not_spendable(self):
        for model, recorded in (("H", 86320000), ("B", 108160000), ("M", 86840000)):
            with self.subTest(book=model):
                for asof in (ARCHIVE_POST, NEXT_SESSION, NOV_CLOSE):
                    flows, key = projection(self.income, self.inputs, model, asof, self.previous)
                    self.assertEqual(key["settlement_date"], ARCHIVE_POST)
                    self.assertEqual(key["observed_paid_micro"], recorded)
                    self.assertEqual(key["status"], "UNVERIFIED_RATE")
                    self.assertIsNone(key["posted_micro"])
                    self.assertIsNone(key["available_date"])
                    self.assertTrue(flows[-1]["rights_unknown"])
                    self.assertTrue(flows[-1]["cash_unknown"])

    def test_accepted_synthetic_terms_flow_through_common_module(self):
        patched = terms(self.previous, [fictional_release()])
        for model, amount in (("H", 86320000), ("B", 108160000), ("M", 86840000)):
            with self.subTest(book=model):
                baseline, _ = projection(self.income, self.inputs, model, ORIGIN, self.previous)
                updated, t = projection(self.income, self.inputs, model, ORIGIN, patched)
                self.assertEqual(t["accrued_micro"], amount)
                self.assertEqual(updated[-1]["known_rights_micro"] - baseline[-1]["known_rights_micro"], amount)
                self.assertFalse(updated[-1]["rights_unknown"])
                end_of_post, t = projection(self.income, self.inputs, model, ARCHIVE_POST, patched)
                self.assertEqual(t["posted_micro"], amount)
                self.assertIsNone(t["available_date"])
                self.assertFalse(end_of_post[-1]["cash_unknown"])
                _, t = projection(self.income, self.inputs, model, NEXT_SESSION, patched)
                self.assertEqual(t["available_date"], NEXT_SESSION)

    def test_confirmed_schedule_alone_does_not_post_a_payment(self):
        inputs = deepcopy(self.inputs)
        inputs["settlements"] = [row for row in self.inputs["settlements"]
                                 if (row["issue"], row["origin"]) != (ISSUE, ORIGIN)]
        flows, key = projection(self.income, inputs, "B", NEXT_SESSION,
                                terms(self.previous, [fictional_release()]))
        self.assertEqual(key["remaining_micro"], 108160000)
        self.assertIsNone(key["settlement_date"])
        self.assertIsNone(key["available_date"])
        self.assertFalse(flows[-1]["cash_unknown"])

    def test_future_changes_do_not_cross_the_cut_and_quantity_is_checked_on_entry(self):
        mutated = deepcopy(self.inputs)
        mutated["events_t"][0]["prior"] = "999"
        for row in mutated["settlements"]:
            if (row["model"], row["issue"], row["origin"]) == ("H", ISSUE, ORIGIN):
                row["amount_micro"] = "BROKEN_FUTURE_VALUE"
        self.assertEqual(projection(self.income, self.inputs, "H", BEFORE, self.previous),
                         projection(self.income, mutated, "H", BEFORE, self.previous))
        with self.assertRaisesRegex(ValueError, "T_ORIGIN_POSITION_INCONSISTENT"):
            projection(self.income, mutated, "H", ORIGIN, self.previous)
