"""Независимая оценка сдвинутых позиций и границы при постоянных разностях"""

from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r216 import feed
from r216.results.astra.api import ranking, study


def _tiny(b, h, m, held):
    """Учебная акция за 100 USD и один выпуск в трех счетах"""
    return {
        "id": feed.FINAL,
        "prices": {"x": 100 * feed.USD},
        "books": {key: {"nav": nav * feed.USD, "shares": {"x": 1} if key in held else {}}
                  for key, nav in zip("BHM", (b, h, m))},
    }


class TestRanking(unittest.TestCase):
    def test_primary(self):
        report = study()
        last = report["cases"][feed.FINAL]["orders"]
        summary = report["summary"]
        self.assertEqual(summary["strict_orders"]["100"], ["BHM"])
        self.assertEqual([len(v) for v in summary["strict_orders"].values()], [1, 4, 6])
        self.assertEqual(summary["triple_tie_bp"], "40642891226/79959997")
        self.assertEqual(last["MBH"]["shifts_bp"], last["MHB"]["shifts_bp"])
        for order, t in (("MHB", "54/61"), ("MBH", "54/101")):
            row = last[order]
            self.assertEqual(row["rho_bp"], summary["triple_tie_bp"])
            self.assertEqual(row["dual_weight"], t)
            self.assertEqual(set(row["gaps_usd"].values()), {"0"})
            self.assertLess(Q(row["pair_bound_bp"]), 500)
            self.assertLess(Q(row["worst_usd"]["500"]), 0)
        self.assertEqual(summary["gap_count"], 22)
        self.assertEqual(summary["false_orders_at_stress"], {
            "100": {"2020-06-30": ["MBH"]},
            "500": {"2020-06-11": ["MHB", "MBH"], feed.FINAL: ["MHB", "MBH"]},
            "1000": {},
        })

    def test_final_witnesses_and_dual(self):
        c = feed.cases()[-1]
        for order, row in ranking(c)["orders"].items():
            radius = Q(row["rho_bp"]) / 10000
            z = {i: Q(v) / 10000 for i, v in row["shifts_bp"].items()}
            self.assertEqual(z.keys(), c["prices"].keys())
            self.assertEqual(max(map(abs, z.values())), radius)
            a, b, d = (c["books"][i] for i in order)

            def nav(book):
                return book["cash"] + book["rights"] + book["pending"] + sum(
                    n * c["prices"][i] * (1 + z[i]) for i, n in book["shares"].items())

            first, second = nav(a) - nav(b), nav(b) - nav(d)
            self.assertGreaterEqual(min(first, second), 0)
            t = Q(row["dual_weight"])
            self.assertTrue(0 <= t <= 1)
            weights = (t, 1 - 2 * t, t - 1)
            books = (a, b, d)
            const = sum(w * v["nav"] for w, v in zip(weights, books))
            slope = sum(price * abs(sum(w * v["shares"].get(i, 0)
                                         for w, v in zip(weights, books)))
                        for i, price in c["prices"].items())
            self.assertEqual(min(first, second), const + radius * slope)
            if radius:
                self.assertLess(const, 0)
                self.assertEqual(const + radius * slope, 0)

    def test_all_stresses(self):
        for c in feed.cases():
            orders = ranking(c)["orders"]
            self.assertEqual(set(orders), {"BHM", "BMH", "HBM", "HMB", "MHB", "MBH"})
            for row in orders.values():
                self.assertEqual(row["status"], "OK")
                self.assertEqual("shifts_bp" in row, c["id"] == feed.FINAL)
                r = Q(row["rho_bp"])
                self.assertTrue(0 <= Q(row["pair_bound_bp"]) <= r <= 10000)
                for stress in feed.STRESS:
                    value = Q(row["worst_usd"][str(stress)])
                    self.assertEqual(value >= 0, stress >= r)

    def test_opposite_slopes(self):
        # При B-H = -1 + 100z и H-M = -1 - 100z обе пары достигают нуля отдельно
        row = ranking(_tiny(199, 200, 201, "BM"))["orders"]["BHM"]
        self.assertEqual(row["pair_bound_bp"], "100")
        self.assertEqual((row["status"], row["rho_bp"]), ("NONE", None))
        self.assertEqual((row["dual_weight"], row["upper_at_10000_usd"]), ("1/2", "-1"))
        self.assertNotIn("shifts_bp", row)

    def test_ties_and_zero_price(self):
        tied = ranking(_tiny(199, 200, 199, "BM"))["orders"]["BHM"]
        self.assertEqual(tied["rho_bp"], "100")
        self.assertEqual(set(tied["worst_usd"].values()), {"0"})
        self.assertEqual(tied["shifts_bp"], {"x": "100"})
        fixed = ranking(_tiny(150, 150, 150, "BHM"))["orders"]["BHM"]
        self.assertEqual(fixed["rho_bp"], "0")
        self.assertEqual(set(fixed["worst_usd"].values()), {"0"})
        edge = ranking(_tiny(100, 200, 200, "HM"))["orders"]["BHM"]
        self.assertEqual(edge["rho_bp"], "10000")
        self.assertEqual(edge["shifts_bp"], {"x": "-10000"})
