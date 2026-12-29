"""Старт, денежные границы и комплектность счетов R94"""

import unittest

from prepare import HQ, OLD, combine, read, validate_days


class CommonInputs(unittest.TestCase):
    def setUp(self):
        self.items = [read(OLD / f"sol_{i}/output/screen.csv") for i in (2, 3, 4)]

    def test_scope(self):
        records = combine(self.items)
        self.assertEqual(len(records), 135)
        self.assertEqual(sum(int(r["missing"]) for r in records if r["window"] == "YEAR"), 25)

    def test_missing_and_duplicate(self):
        row = self.items[0].pop()
        with self.assertRaises(ValueError):
            combine(self.items)
        self.items[0].extend([row, row])
        with self.assertRaises(ValueError):
            combine(self.items)

    def test_wrong_boundary(self):
        self.items[1][0]["start"] = "2019-01-02"
        with self.assertRaises(ValueError):
            combine(self.items)

    def test_balance(self):
        self.items[1][0]["cash_usd"] = "0"
        with self.assertRaises(ValueError):
            combine(self.items)

    def test_gap(self):
        days = read(HQ / "r70/archive/daily.csv")
        with self.assertRaises(ValueError):
            validate_days(combine(self.items), days[1:])
