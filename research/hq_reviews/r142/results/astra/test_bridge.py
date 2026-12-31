"""Только вымышленные наборы годовых потерь"""

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r142 import feed
from r142.results.astra.api import bridge


def inputs(x, y):
    return dict(x=x, y=y, wx=feed.tail(x)[1], wy=feed.tail(y)[1], w=feed.integral(x, y))


class TestBridge(unittest.TestCase):
    def test_midpoint_reverses_sign(self):
        y = (0.5, 0.25, 0.375) + (0.0,) * 17
        x = (0.0, 0.625, 0.5) + (0.0,) * 17
        case = inputs(x, y)
        self.assertEqual(case["w"][:3], (0.2, 0.5, 0.3))
        result = bridge(case)
        self.assertEqual(result["interior"], 1)
        self.assertEqual(result["gap"], 0.125)
        self.assertAlmostEqual(result["linked"], 0.125)
        self.assertEqual(result["midpoint"], -0.0625)
        back = inputs(y, x)
        self.assertEqual(back["w"], case["w"])
        reverse = bridge(back)
        for key in ("gap", "linked", "midpoint"):
            self.assertEqual(reverse[key], -result[key])

    def test_identical_lines_and_simultaneous_crossing(self):
        x = (0.5, 0.5, 0.0, 0.25) + (0.0,) * 21
        y = (0.0, 0.0, 0.5, 0.25) + (0.0,) * 21
        case = inputs(x, y)
        self.assertEqual(case["w"][:4], (0.25, 0.25, 0.4, 0.1))
        # На втором конце 0,8 массы несет потерю 0,5 и 0,2 массы потерю 0,25
        self.assertAlmostEqual(bridge(case)["linked"], 0.5 - (0.8 * 0.5 + 0.2 * 0.25))

    def test_endpoint_only_tie(self):
        x = (0.5,) + (0.0,) * 19
        y = (0.5, 0.5) + (0.0,) * 18
        case = inputs(x, y)
        self.assertEqual(case["w"][:2], (1.0, 0.0))
        self.assertEqual(bridge(case), dict(gap=0, linked=0, midpoint=-0.125, interior=0))

    def test_equal_annual_products_can_have_monthly_effects(self):
        from r142.results.astra.run import evaluate

        case = inputs((0.0,), (0.0,))
        gx = (2.0, 0.5) + (1.0,) * 10
        case["months"] = tuple(dict(gx=g, gy=1.0) for g in gx)
        case["k"] = tuple(feed.mean(1.0, 1.0) / feed.mean(g, 1.0) for g in gx)
        result = evaluate(case)
        self.assertEqual(result["counts"]["monthly_support"], 2)
        self.assertEqual(result["values"]["linked"], 0)
        case["k"] = (0.0,) + case["k"][1:]
        with self.assertRaises(ValueError):
            evaluate(case)

    def test_thin_interval_is_not_a_tie(self):
        peak = math.nextafter(0.25, 1.0)
        x = (0.5, 0.0, peak) + (0.0,) * 17
        y = (0.0, 0.5, peak) + (0.0,) * 17
        case = inputs(x, y)
        self.assertEqual(case["w"][2], 4 * (peak - 0.25))
        self.assertEqual(bridge(case)["interior"], 1)


class TestGuard(unittest.TestCase):
    def test_difference_with_small_support(self):
        from r142.results.astra.report import allowed

        old = tuple(range(1, 21))
        new = tuple(a + (a <= 4) for a in old)
        self.assertFalse(allowed([new], [old]))
        self.assertTrue(allowed([tuple(a + (a <= 5) for a in old)], [old]))
