import unittest
from fractions import Fraction
from unittest.mock import patch

import joint as j


class Integration(unittest.TestCase):
    def test_scope_and_duplicates(self):
        rows = j.saved("sol_3", "patches")
        sources = j.saved("sol_3", "sources")
        for changed in (
            rows + rows[:1],
            [dict(rows[0], scope="KNOWN_BY_SIGNAL")],
            [dict(rows[0], case_id="T|2020-10-08")],
        ):
            with self.assertRaises(ValueError):
                j.changes(changed, sources)

    def test_separate_fe(self):
        dv = j.corrections("sol_3")
        states = j.fe(dv)
        self.assertEqual(len(states), 6)
        for row in states:
            self.assertEqual(row["nominal_micro"], {"B": 0, "H": 68250000, "M": 64350000}[row["model"]])
            self.assertEqual(row["strict"], "STOP")
            self.assertEqual(row["carry"] == "ZERO_RECORDED", row["model"] == "B")
            self.assertEqual(row["available_micro"], 0)

    def test_opening(self):
        days, _ = j.r68(j.corrections("sol_3"))
        by = j.index(days, "model", "date")
        for m in "HBM":
            a, b = [by[m, t] for t in ("2020-03-02", "2020-03-03")]
            self.assertEqual(
                b["available_from_prior_micro"] - a["available_from_prior_micro"], a["paid_micro"]
            )
            self.assertIsNone(by[m, "2020-10-08"]["earned_micro"])
            self.assertIsNone(by[m, "2020-11-02"]["paid_micro"])
            self.assertIsNone(by[m, "2020-11-03"]["available_from_prior_micro"])

    def test_reference_is_not_a_source(self):
        original = j.read

        def read(name, folder=j.SHARED):
            rows = original(name, folder)
            if name == "reference":
                for row in rows:
                    if row["date"] == "2020-10-08":
                        row["earned_micro"] = "0"
            return rows

        with patch.object(j, "read", read):
            days, _ = j.r68(j.corrections("sol_3"))
        self.assertEqual([x["earned_micro"] for x in days if x["date"] == "2020-10-08"], [None] * 3)

    def test_exchange_journal(self):
        records = j.conversions(j.corrections("astra", "sol_4"))
        self.assertEqual(len(records), 13)
        self.assertEqual(sum(r["retained"] for r in records), 3)
        for r in records:
            self.assertEqual(r["free_cash_delta"], 0)
            self.assertEqual(r["successor_available_delta"], 0)
            if r["retained"]:
                self.assertIsNone(r["cash_claim"])
            if "|CMX-" in r["event_id"]:
                self.assertEqual(r["special_claim"], Fraction("7.50"))
                self.assertIsNone(r["cash_claim"])
            if "|CBE-" in r["event_id"]:
                self.assertIsNone(r["gap_close_usd"])
                self.assertEqual(r["gap_price_kind"], "FUND_VALUATION")

    def test_reference_is_not_a_last_trade(self):
        rows = j.conversions(j.corrections("astra", "sol_4"))
        dates = {"AGC-200108": "2001-08-28", "HET-200801": "2008-01-25"}
        seen = []
        for row in rows:
            issue = row["event_id"].split("|")[1]
            if issue in dates:
                seen.append(issue)
                self.assertEqual(row["last_positive_prc_date"], dates[issue])
                self.assertIsNone(row["last_trade_date"])
        self.assertCountEqual(seen, list(dates) * 2)

    def test_unchanged_dates(self):
        rows = j.corrections("astra", "sol_4")
        for r in rows:
            if r["field"] == "economic_from" and "|HET-" in r["case_id"]:
                r["new"] = "2008-01-28"
        with self.assertRaises(ValueError):
            j.conversions(rows)
