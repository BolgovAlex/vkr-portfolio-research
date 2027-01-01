"""Края доли, знак полного роста и независимая формула разницы B и H"""

from copy import deepcopy
from decimal import Decimal as D, localcontext
from fractions import Fraction as F
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r191 import feed
from r191.results.astra import api


def _example(*nav):
    return [
        dict(version="R19", book="H", regime=i, weight=feed.WEIGHTS[i],
             status="PASS", nav_usd=D(amount))
        for i, amount in enumerate(nav)
    ]


class KellyTests(unittest.TestCase):
    def test_published_gap_and_cash(self):
        result = api.study()
        data = feed.books("R19")
        self.assertEqual(list(result), ["H", "B", "M", "pair"])
        pair = result["pair"]
        self.assertTrue(pair["cash_unique"])
        self.assertEqual(D(pair["min_b_minus_h_usd"]), D("1605.998611"))
        with localcontext() as ctx:
            ctx.prec = 70
            # Один логарифм произведения вместо разности двух средних
            product = D(1)
            for i, power in enumerate((1, 4, 4)):
                b = D(str(data["B"][i]["nav_usd"]))
                h = D(str(data["H"][i]["nav_usd"]))
                self.assertGreater(b, h)
                product *= (b / h) ** power
            gap = 10000 * product.ln() / 9
            self.assertEqual(pair["log_gap_bp"], format(gap, ".18f"))
            self.assertEqual(format(gap, ".6f"), "378.482961")
            for book in ("H", "B"):
                r = result[book]
                self.assertEqual(r["status"], "PASS")
                self.assertLess(D(r["slope_one"]), D(r["mean_return"]))
                self.assertLess(D(r["mean_return"]), 0)
                self.assertEqual(D(r["optimal_x"]), 0)
                self.assertEqual(D(r["optimal_log_bp"]), 0)
                self.assertTrue(r["unique"])
                levels = [D(x) for x in r["levels_bp"].values()]
                self.assertEqual(levels, sorted(levels, reverse=True))
                entry, tie, full = map(D, r["cash_thresholds"].values())
                self.assertLess(full, tie)
                self.assertLess(tie, entry)
                self.assertEqual(entry, D(r["mean_return"]))
                self.assertLess(abs(10000 * (1 + tie).ln() - D(r["log_full_bp"])), D("1e-14"))
        self.assertEqual(result["M"]["status"], "UNKNOWN")
        self.assertIsNone(result["M"]["optimal_x"])

    def test_negative_full_log_with_positive_interior(self):
        rows = _example(100000, 50000, 175000)
        saved = deepcopy(rows)
        r = api.kelly(rows)
        self.assertEqual(rows, saved)
        with localcontext() as ctx:
            ctx.prec = 70
            self.assertEqual(r["optimal_x"], format(D(1) / 3, ".18f"))
            for key, factor in (("log_full_bp", D(7) / 8), ("optimal_log_bp", D(25) / 24)):
                self.assertEqual(r[key], format(40000 * factor.ln() / 9, ".18f"))
            self.assertLess(D(r["log_full_bp"]), 0)
            self.assertGreater(D(r["optimal_log_bp"]), 0)

    def test_quadratic_both_signs(self):
        with localcontext() as ctx:
            ctx.prec = 60
            for first, numerator in ((175000, 14), (50000, 4)):
                r = api.kelly(_example(first, 50000, 175000))
                self.assertEqual(r["optimal_x"], format(D(numerator) / 27, ".18f"))

    def test_endpoint_equalities_and_flat_mixture(self):
        for last, key, x in ((125000, "mean_return", 0), (150000, "slope_one", 1)):
            r = api.kelly(_example(100000, 75000, last))
            self.assertEqual(D(r[key]), 0)
            self.assertEqual(D(r["optimal_x"]), x)
            self.assertTrue(r["unique"])
        self.assertFalse(api.kelly(_example(100000, 100000, 100000))["unique"])
        zero_mean = (F(0), F(-1, 4), F(1, 4))
        self.assertFalse(api._cash_unique(zero_mean, tuple(-x for x in zero_mean)))

    def test_incomplete_or_invalid(self):
        rows = _example(100000, 50000, 175000)
        missing = dict(rows[1], status="UNKNOWN", nav_usd=None)
        r = api.kelly([rows[0], missing, rows[2]])
        self.assertEqual(r["status"], "UNKNOWN")
        self.assertIsNone(r["log_full_bp"])
        for bad in ({"nav_usd": D(0)}, {"weight": F(0)}, {"book": "B"}, {"regime": 2}):
            with self.assertRaisesRegex(ValueError, "^STOP"):
                api.kelly([rows[0], dict(rows[1], **bad), rows[2]])


if __name__ == "__main__":
    unittest.main()
