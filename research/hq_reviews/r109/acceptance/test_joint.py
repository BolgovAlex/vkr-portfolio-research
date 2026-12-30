"""Проверки стыков модулей на опубликованном примере отказа."""

import csv
import gzip
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint as j


def pick(rows, t):
    return next(
        x for x in rows if (x["model"], x["budget"], x["step"]) == ("H", "1", str(t))
    )


class Joint(unittest.TestCase):
    def setUp(self):
        def ledger(t):
            return pick(j.read(j.P / "shared/ledger.csv"), t)

        self.row = ledger(32)
        before = ledger(31)
        self.prior = tuple(int(before[n]) for n in ("cash", "earned", "sales"))
        self.orders = {}
        self.old = {}
        with gzip.open(j.P / "shared/orders.csv.gz", "rt") as src:
            for x in csv.DictReader(src):
                if (x["model"], x["budget"]) != ("H", "1"):
                    continue
                if x["step"] == "31" and int(x["after"]):
                    self.old[x["key"]] = int(x["after"]), int(x["close"])
                if x["step"] == "32":
                    self.orders[x["key"]] = x
                if x["step"] == "33":
                    break
        self.cash = pick(j.read(j.OUT / "sol_3/output/states.csv"), 32)
        self.cost = pick(j.read(j.OUT / "sol_4/output/steps.csv"), 32)

    def verify(self):
        return j.check_step(
            ("H", "1", 32),
            self.row,
            self.orders,
            self.old,
            self.prior,
            self.cash,
            self.cost,
        )

    def test_next(self):
        positions, money, stats = self.verify()
        self.assertEqual(positions, {"T061": (235, 3951), "T063": (216, 4083)})
        self.assertEqual(sum(money), 86022610101)
        self.assertEqual(stats["failed"], 1)

    def test_wrong_fill(self):
        self.orders["T061"]["price"] = "4629"
        with self.assertRaises(ValueError):
            self.verify()

    def test_missing_sale(self):
        del self.orders["T062"]
        with self.assertRaises(ValueError):
            self.verify()

    def test_cancelled(self):
        self.orders["T064"]["sent"] = "255"
        with self.assertRaises(ValueError):
            self.verify()

    def test_paid_today(self):
        self.cash["released_sales_micro"] = self.row["sales"]
        with self.assertRaises(ValueError):
            self.verify()

    def test_double_fee(self):
        self.cost["total_cost"] = str(
            int(self.cost["total_cost"]) + int(self.row["fee"])
        )
        with self.assertRaises(ValueError):
            self.verify()

    def test_wrong_right(self):
        self.orders["T061"]["dividend"] = "0"
        with self.assertRaises(ValueError):
            self.verify()

    def test_margin_phase(self):
        self.row["before_rights10"] = self.row["close10"]
        with self.assertRaises(ValueError):
            self.verify()

    def test_tail(self):
        with self.assertRaises(ValueError):
            j.fraction_ok("0.013", j.Fraction(14, 1000), "потеря")

    def test_duplicate(self):
        with self.assertRaises(ValueError):
            j.index([self.row, self.row], 2, "step")
