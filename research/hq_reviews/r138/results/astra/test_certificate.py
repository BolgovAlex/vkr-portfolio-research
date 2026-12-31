"""Вымышленные условия, точные решения заданы аналитически"""

import sys
import unittest
from fractions import Fraction as F
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r138 import feed
from r138.results.astra.api import bound_before, certificate


def compare(c, e, w, buys, sales):
    # В тесте доступна только разбивка расходов, без F, A и вектора retain
    s = dict(c=c, e=e, targets={"robust": w},
             plans={"robust": {"retain": dict(B=float(buys), S=float(sales))}})
    return certificate(s, "robust")


class TestCertificate(unittest.TestCase):
    def test_no_demand_still_forces_sales(self):
        old = (0.1,) * 8
        simple: dict = feed.simple(old, 0, old, exact=True)
        self.assertEqual(simple["Bmax"], 0)
        gap = F(4, 5) - sum(simple["v"])
        self.assertEqual(gap, F(16, 25) * F(1999, 1000000))
        result = compare(old, 0, old, 0, 0)
        for key in ("bound", "refined"):
            self.assertAlmostEqual(result[key], float(gap), places=14)
        # При двух разных исходах одинаковый объем дает разные знаки
        for change in (F(-1, 100), F(1, 100)):
            gain = gap * (change + F(1999, 1000000))
            self.assertEqual(gain > 0, change > 0)

    def test_one_cap_with_mandatory_sale(self):
        a, b = F(2001, 1000000), F(1999, 1000000)
        exact = (1 - b / 2) / (10 + a)
        args = (0.0,), 0.5, (0.1,)
        simple: dict = feed.simple(*args, exact=True)
        spent = sum(simple["v"])
        result = compare(*args, exact, 0.5)
        self.assertLess(result["refined"], result["bound"])
        self.assertAlmostEqual(result["refined"], float(exact - spent), places=14)

    def test_cash_plateau_and_empty_target(self):
        self.assertEqual(bound_before((0.08, 0), 0.9, (0.08, 0.08)), 0)
        self.assertEqual(bound_before((0,), 1, (0.1,)), 0)
        self.assertEqual(compare((), 0, (), 0, 0), {"bound": 0, "refined": 0})
        with self.assertRaises(ValueError):
            bound_before((0.2,), 0.81, (0.1,))


class TestDisclosure(unittest.TestCase):
    def test_constant_and_small_residue(self):
        from r138.results.astra.report import means_bp, safe

        self.assertFalse(safe([0.0] * 65 + [0.8] * 201 + [0.7] * 4))
        points = [dict(gap=i / 10000, bound=(i + 1) / 10000,
                       refined=(i + int(i < 5)) / 10000) for i in range(1, 21)]
        means = means_bp(points)
        self.assertEqual(means["gap"], 10.5)
        self.assertIsNone(means["bound"])
        self.assertIsNone(means["refined"])
