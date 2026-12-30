"""Проверки денежной сверки на опубликованных записях R122"""

import csv
import unittest
from fractions import Fraction
from pathlib import Path

from api import accruals
from audit import audit, fixture_inventory, reconcile
from run import summarize


SHARED = Path(__file__).resolve().parents[2] / "shared"


def rows(name):
    with (SHARED / f"{name}.csv").open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


class PublishedRightsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.daily, cls.claims, cls.books = audit(SHARED)
        cls.report = summarize(cls.daily, cls.claims, cls.books)
        cls.focus = cls.report["focus"]

    def test_all_books_and_exact_day_reconciliation(self):
        self.assertEqual((len(self.daily), len(self.claims), len(self.books)), (2280, 343, 9))
        self.assertEqual(self.report["daily_status"], {"MATCH": 2258, "UNKNOWN": 22})
        self.assertEqual(self.report["schedule_status"], {
            "AFTER_BOOK": 11, "AFTER_S04_WINDOW": 6, "DATED_WITHIN_BOOK": 304, "UNKNOWN": 22,
        })
        self.assertEqual(self.report["documented_fix_rows"], 9)
        self.assertTrue(all(row["residual_if_complete_usd"] == 0
                            for row in self.daily if row["earned_usd"] is not None))
        self.assertTrue(all(row["actual_spendable"] == row["settlement_date"] == "UNKNOWN"
                            for row in self.claims))
        self.assertTrue(all(row["opening_cash_usd"] == 100_000 for row in self.books))

    def test_137_recognition_and_later_only_aggregate(self):
        example = self.focus["B_2019_137"]
        claim, earned, due_day = example["claim"], example["ex_day"], example["planned_day"]
        self.assertEqual(claim["prior"], 116)
        self.assertEqual(claim["rate_usd_per_prior_share"], Fraction("0.91"))
        self.assertEqual(claim["known_increment_vs_omitting_fix_usd"], Fraction("105.56"))
        self.assertEqual(earned["observed_delta_rights_usd"], Fraction("105.56"))
        self.assertEqual(earned["observed_nontrade_cash_sales_usd"], 0)
        self.assertEqual(claim["planned_date"], "2019-03-01")
        self.assertEqual(due_day["observed_delta_rights_usd"], Fraction("-191.8475"))
        self.assertEqual(due_day["observed_nontrade_cash_sales_usd"], Fraction("191.8475"))
        self.assertEqual(due_day["observed_other_usd"], 0)

    def test_249_due_after_own_end_and_same_day_sale(self):
        example = self.focus["H_2020_249"]
        claim, earned = example["claim"], example["ex_day"]
        self.assertEqual(claim["prior"], 138)
        self.assertEqual(claim["nominal_usd"], Fraction("89.70"))
        self.assertEqual((claim["planned_date"], claim["schedule"]), ("2021-01-08", "AFTER_BOOK"))
        self.assertEqual(earned["earned_usd"], Fraction("219.58"))
        self.assertEqual(earned["observed_delta_rights_usd"], Fraction("213.33"))
        self.assertEqual(earned["observed_nontrade_cash_sales_usd"], Fraction("6.25"))
        self.assertEqual(example["fresh_2021_anchor"]["observed_rights_usd"], 0)
        self.assertEqual(example["fresh_2021_anchor"]["observed_cash_usd"], 100_000)
        sale = self.focus["H_2020_same_day_exit_97"]
        self.assertEqual((sale["prior"], sale["closing"], sale["nominal_usd"]), (268, 0, Fraction("56.95")))

    def test_first_unknown_not_filled_from_reported_cash(self):
        evidence = self.focus["first_unexplained_day"]
        self.assertEqual({item["day"]["model"] for item in evidence}, {"H", "B", "M"})
        values = {"H": Fraction("18.75"), "B": Fraction("37.50"), "M": Fraction("21.25")}
        for item in evidence:
            day = item["day"]
            claim, = item["claims"]
            self.assertEqual((day["date"], claim["issue"]), ("2019-05-31", "274"))
            self.assertIsNone(claim["rate_usd_per_prior_share"])
            self.assertIsNone(claim["planned_date"])
            self.assertIsNone(claim["nominal_usd"])
            self.assertIsNone(day["earned_usd"])
            self.assertIsNone(day["residual_if_complete_usd"])
            self.assertEqual(day["known_earned_usd"], 0)
            self.assertEqual(day["observed_other_minus_known_usd"], values[day["model"]])

    def test_physically_cut_prefix_preserves_announced_due(self):
        cases = [
            ("2019", "B", "2019-02-13", "137", "2019-03-01"),
            ("2020", "H", "2020-12-14", "249", "2021-01-08"),
        ]
        for year, model, cutoff, issue, due in cases:
            with self.subTest(year=year, model=model):
                calendar = [row for row in rows("calendar")
                            if (row["year"], row["model"]) == (year, model) and row["date"] <= cutoff]
                fixture = [row for row in rows("fixture")
                           if (row["year"], row["model"]) == (year, model) and row["date"] <= cutoff]
                dates = {row["date"] for row in calendar}
                actions = [row for row in rows("actions") if row["date"] in dates]
                states = accruals(calendar, fixture_inventory(calendar, fixture), actions)
                self.assertEqual(states[-1]["date"], cutoff)
                self.assertEqual(states[-1]["due"][issue], due)
                expected = next(row for row in self.daily
                                if (row["year"], row["model"], row["date"]) == (year, model, cutoff))
                self.assertEqual(states[-1]["earned"], expected["earned_usd"])

    def test_unknown_trade_leaves_independent_rights(self):
        base = dict(year="2019", model="H")
        dates = ["2018-12-31", "2019-01-02"]
        days = [dict(base, date=when, known_earned=Fraction(n), earned=Fraction(n), missing=[])
                for n, when in enumerate(dates)]
        accounts = [dict(base, date=when, settled_cash_usd="100", unsettled_sales_usd="0",
                         dividend_receivables_usd=str(n)) for n, when in enumerate(dates)]
        fills = [dict(base, date=dates[1], issue="81", ordinal="0", qty="1", price="UNKNOWN", fee="0")]
        _, day = reconcile(days, accounts, fills)
        self.assertEqual(day["observed_delta_rights_usd"], 1)
        self.assertEqual(day["earned_usd"], 1)
        self.assertIsNone(day["observed_nontrade_cash_sales_usd"])
        self.assertIsNone(day["residual_if_complete_usd"])
        self.assertEqual(day["status"], "UNKNOWN")
