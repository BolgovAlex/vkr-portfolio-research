"""Проверка по независимой записи D, общей цене и касанию нуля"""

from fractions import Fraction
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r203 import feed
from r203.results.astra import api


class Loss(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = api.study()

    def test_decisions(self):
        cases = self.data["cases"]
        yes = {k for k, r in cases.items() if r["reversal"] == "YES"}
        self.assertEqual(yes, {
            "H/2020-01-31", "M/2020-01-31", "B/2020-06-30",
            "H/2020-06-30", "M/2020-06-30",
        })
        self.assertTrue(all(cases[k]["unfilled"]["exact"] == 0 for k in yes))
        self.assertEqual(self.data["summary"]["overall"]["reversal"],
                         {"YES": 5, "NO": 27, "UNKNOWN": 4})
        for c in feed.cases():
            r = cases[c["id"]]
            # D = сумма(qp + f - nm + (n - q)v)
            constant = 0
            coeff = {}
            scale = 0
            for line in feed.lines(c):
                delta = line["n"] - line["q"]
                trade = line["q"] * line["price"] if line["q"] else 0
                constant += trade + line["fee"] - line["n"] * line["m"]
                if line["v"] is not None:
                    constant += delta * line["v"]
                elif delta:
                    coeff[c["end"] + "/" + line["security"]] = delta
                    scale += delta * line["m"]
            total = r["total"]
            self.assertEqual((total["constant"], total["coeff"]), (constant, coeff))
            self.assertEqual(constant, r["cut"]["constant"] + r["submission"]["constant"])
            if coeff:
                self.assertIsNone(total["exact"])
                self.assertIsNone(r["exact_bp"]["total"])
                self.assertLess(r["execution"], 0)
                self.assertLess(constant + scale, 0)
                self.assertGreater(constant + 2 * scale, 0)
                self.assertEqual(Fraction(total["scale_zero"]) * scale + constant, 0)
                ray = total["rays"]["POS"]
                self.assertGreater(constant + coeff[ray["key"]] * ray["above_micros"], 0)
            else:
                self.assertEqual(r["reversal"] == "YES", constant * r["execution"] < 0)

    def test_linked_price_and_distinct_capitals(self):
        p = self.data["pairs"]["H-M/2020-02-28"]
        usd, bp = p["usd_micros"], p["bp"]
        self.assertEqual(len(p["shared_keys"]), 5)
        self.assertEqual(sorted(usd["coeff"].values()), [-9, -7, -4])
        self.assertEqual(usd["hi"], 1673025999)
        self.assertIsNone(usd["independent"]["hi"])
        self.assertIsNone(bp["hi"])
        key = "2020-03-31/CUSIP.00206R102"
        self.assertNotIn(key, usd["coeff"])
        self.assertGreater(Fraction(bp["slope_bp"][key]), 0)
        self.assertEqual((usd["sign"], bp["sign"]), ("UNKNOWN", "UNKNOWN"))
        self.assertEqual(len(self.data["pairs"]), 36)

    def test_zero_contact_and_cancellation(self):
        price = "end/TEST"
        a = api._form(0, {price: 2})
        self.assertEqual(a["sign"], "UNKNOWN")
        self.assertEqual(api._reversal(1, a), "NO")
        self.assertEqual(api._reversal(-1, a), "UNKNOWN")
        self.assertEqual(api._reversal(0, api._form(-1, {})), "NO")
        gap = api._contrast({"total": api._form(3, {price: 2})}, {"total": a}, False)
        self.assertEqual((gap["exact"], gap["sign"]), (3, "POS"))
        self.assertEqual(gap["independent"]["sign"], "UNKNOWN")

    def test_reject_fee_on_zero_fill(self):
        c = next(c for c in feed.cases() if any(not f["q"] for f in c["fills"].values()))
        refusal = next(f for f in c["fills"].values() if not f["q"])
        refusal["fee"] = 1
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.loss(c)
