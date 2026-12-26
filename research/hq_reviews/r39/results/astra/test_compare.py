"""Авторские проверки на искусственных распределениях без чтения рыночных таблиц"""
from dataclasses import replace
from decimal import Decimal as D
from fractions import Fraction as Q
import math
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from research.hq_reviews.r39.results.astra import compare as model, source


def forecast(ids, row):
    return model.Forecast(tuple(ids), tuple(tuple(row(i)) for i in range(60)), Q(1,60), ("month",))


def compare(h, b):
    return model.compare(h,b,"synthetic")


class Comparison(unittest.TestCase):
    def setUp(self):
        self.h = forecast("xyz", lambda i:(Q(i-29,1000),Q(-1,20),Q(1,10)))
        self.b = forecast("xyz", lambda i:(Q(i-17,800),Q(-1,40),Q(1,4)))

    def test_equal(self):
        result = compare(self.h, self.h)
        self.assertEqual(D(result["comparison"][0]["b_minus_h_bp"]), 0)
        self.assertTrue(all(D(r["change_bp"]) == 0 for r in result["leave_one_out"]))

    def test_independent_permutation(self):
        first = compare(self.h, self.b)
        second = compare(self.h, replace(self.b, returns=tuple(reversed(self.b.returns))))
        self.assertNotEqual(first["scenarios"], second["scenarios"])
        for name in ("summary","comparison","leave_one_out"):
            self.assertEqual(first[name], second[name])

    def test_column_order(self):
        shuffled = replace(self.b, ids=("z","x","y"), returns=tuple((z,x,y) for x,y,z in self.b.returns))
        self.assertEqual(compare(self.h, self.b), compare(self.h, shuffled))

    def test_intersection(self):
        other = forecast("zya", lambda i:(Q(1,10),Q(-1,20),Q(7,10)))
        result = compare(self.h, other)
        row, = result["comparison"]
        self.assertEqual((row["common"],row["h_only"],row["b_only"]), (2,1,1))
        self.assertEqual(D(row["b_minus_h_bp"]), 0)
        self.assertEqual({r["security_id"] for r in result["leave_one_out"]}, {"y","z"})

    def test_missing_and_empty(self):
        full = forecast(map(str, range(1,17)), lambda i:[Q(0)]*16)
        partial = forecast(map(str, range(1,16)), lambda i:[Q(0)]*15)
        result = compare(full, partial)
        self.assertEqual(result["comparison"][0]["weight_exact"], "1/20")
        self.assertEqual(result["comparison"][0]["h_only"], 1)
        empty = compare(full, self.h)
        self.assertTrue(all(D(r["multiplier"]) == 1 for r in empty["scenarios"]))
        self.assertFalse(empty["leave_one_out"])

    def test_fee_and_leave_one_out(self):
        names = tuple(str(i) for i in range(16))
        h = forecast(names, lambda i:[Q(0)]*16)
        b = forecast(names, lambda i:[Q(1,5)]+[Q(0)]*15)
        result = compare(h,b)
        row, = result["comparison"]
        self.assertFalse(row["requested_feasible"])
        self.assertEqual(Q(row["weight_exact"]), Q(625,12503))
        self.assertEqual(D(row["stock_margin"]), 0)
        self.assertEqual([x["below_one"] for x in result["summary"]], [60,0])
        self.assertAlmostEqual(float(row["b_minus_h_bp"]), 10000*math.log1p(0.01), places=11)
        top = result["leave_one_out"][0]
        self.assertEqual(top["security_id"], "0")
        self.assertEqual(D(top["b_minus_h_bp"]), 0)
        self.assertEqual(top["other_weight"], row["weight"])
        self.assertAlmostEqual(float(top["cash"]), 1-15*625/12503*1.0003)
        with self.assertRaises(ValueError):
            model.budget(16,Q(1,20))

    def test_scale_against_reconstruction(self):
        data = {"rows":[[0.002]]*60}
        data["sha256"] = source.digest(struct.pack("<60d", *([0.002]*60)))
        self.assertEqual(len(source.values(["id"], b"id\n"+b"0.002\n"*60, data, data["sha256"])), 60)
        # Даже после неверного умножения на 100 все значения лежат между -1 и 1
        wrong = source.digest(struct.pack("<60d", *([0.2]*60)))
        with self.assertRaisesRegex(ValueError, "scale"):
            source.values(["id"], b"id\n"+b"0.2\n"*60, data, wrong)

    def test_horizon_probability_and_keys(self):
        with self.assertRaises(ValueError):
            compare(self.h, replace(self.b, period=("different",)))
        with self.assertRaises(ValueError):
            replace(self.h, probability=Q(1,59))
        with self.assertRaises(ValueError):
            replace(self.b, ids=("x","y","x"))
        with self.assertRaises(ValueError):
            replace(self.h, returns=self.h.returns[:-1])


if __name__ == "__main__":
    unittest.main()
