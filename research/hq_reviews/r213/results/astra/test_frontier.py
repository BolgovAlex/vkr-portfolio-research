"""Авторские проверки интервалов и границ решения"""

from decimal import Decimal as D, localcontext
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r213 import feed
from r213.results.astra.api import frontier, study


def example(lo, hi, right, cash_l, cash_r, nav=100):
    """Вымышленный год, точная сумма справа"""
    return {
        "months": 12, "pair": "H-M",
        "left": {"nav3_usd": str(nav), "cash3_usd": str(cash_l)},
        "right": {"nav3_usd": str(nav), "cash3_usd": str(cash_r)},
        "levels": {str(rate): {"left_usd": {"low": str(lo), "high": str(hi)},
                               "right_usd": {"low": str(right), "high": str(right)}}
                   for rate in feed.RATES},
    }


class TestFrontier(unittest.TestCase):
    def test_primary(self):
        c = next(c for c in feed.cases() if c["id"] == "STRICT/H-M")
        result = frontier(c)
        point = result["levels"]["10"]["0"]
        self.assertEqual(point["decision"], "PASS")
        self.assertEqual(point["mean_bp"], {"low": "0.990281185840", "high": "0.994520911290"})
        self.assertEqual(point["year_pct"], {"low": "0.118904377569", "high": "0.119413750866"})
        self.assertEqual(result["extra"]["10"]["direction"], "DOWN")
        self.assertTrue(all(x["math_extension"]["event"] == "NONE"
                            for x in result["extra"].values()))

        with localcontext() as ctx:
            ctx.prec = 70
            after = {}
            for side in ("left", "right"):
                cash = D(c[side]["cash3_usd"]) / D(c[side]["nav3_usd"])
                amounts = feed.bounds(c["levels"]["10"][side + "_usd"])
                after[side] = [v - v * (1 - cash) / 1000 for v in amounts]
            for i, key in enumerate(("low", "high")):
                ratio = after["left"][i] / after["right"][1 - i]
                self.assertGreater(ratio, 1)
                self.assertLess(ratio ** 2, D("1.005") ** 45)
                annual = 100 * (ratio ** (D(2) / 45) - 1)
                error = (annual - D(point["year_pct"][key])) * (1 - 2 * i)
                self.assertTrue(0 <= error < D("1e-12"))

    def test_shared_stress(self):
        report = study()
        self.assertEqual(report["summary"]["unchanged_0_100"], 36)
        for c in feed.cases():
            result = report["cases"][c["id"]]
            for rate in feed.RATES:
                region, = result["extra"][str(rate)]["regions"]
                self.assertEqual((region["from_bp"], region["to_bp"]), ("0", "100"))
                self.assertTrue(region["include_from"] and region["include_to"])
                for slip in feed.SLIPS:
                    point = result["levels"][str(rate)][str(slip)]
                    self.assertEqual(point["position"], region["position"])
                    lo, hi = feed.bounds(point["mean_bp"])
                    if hi <= 0:
                        expected = "NO_LEAD"
                    elif lo >= feed.DELTA:
                        expected = "AT_OR_ABOVE_CAP"
                    else:
                        self.assertTrue(0 < lo <= hi < feed.DELTA)
                        expected = "BETWEEN"
                    self.assertEqual(point["position"], expected)

    def test_equal_weights_repeating_fraction(self):
        result = frontier(example("100.5", "100.5", 100, 1, 1, nav=3))
        for rate, grid in result["levels"].items():
            self.assertEqual(result["extra"][rate]["direction"], "CONSTANT")
            for point in grid.values():
                self.assertEqual(point["position"], "AT_OR_ABOVE_CAP")
                self.assertEqual(point["decision"], "FAIL")

    def test_both_endpoints_fail_but_interior_passes(self):
        result = frontier(example("100.5", "100.5", 100, 0, 100))
        a, b, d = result["extra"]["0"]["regions"]
        self.assertEqual((a["from_bp"], a["to_bp"], a["position"]),
                         ("0", "0", "AT_OR_ABOVE_CAP"))
        self.assertEqual(b["decision"], "PASS")
        self.assertFalse(b["include_from"] or b["include_to"])
        self.assertEqual(D(b["to_bp"]) * 201, 10000)
        self.assertTrue(d["include_from"])
        self.assertEqual(d["position"], "NO_LEAD")

    def test_possible_vs_certain(self):
        result = frontier(example(1000, 1001, 999, 0, 100))
        levels = result["levels"]["0"]
        self.assertEqual([levels[k]["decision"] for k in ("5", "10", "25")],
                         ["PASS", "UNKNOWN", "FAIL"])
        extra = result["extra"]["0"]
        self.assertEqual(D(extra["math_extension"]["first_possible_bp"]), 10)
        self.assertTrue(extra["regions"][1]["include_from"])
        self.assertFalse(extra["regions"][1]["include_to"])
        rising = frontier(example("100.1", "100.299", 100, 100, 0))
        event = rising["extra"]["0"]["math_extension"]
        self.assertEqual((D(event["first_possible_bp"]), event["event"]), (20, "CAP"))

    def test_zero_endpoint(self):
        result = frontier(example("100.2", "100.2", 100, 0, 0))
        extension = result["extra"]["10"]["math_extension"]
        self.assertIsNone(extension["first_possible_bp"])
        self.assertEqual(extension["at_10000"]["position"], "UNDEFINED")
        self.assertEqual(extension["at_10000"]["decision"], "UNKNOWN")
        self.assertNotIn("mean_bp", extension["at_10000"])
