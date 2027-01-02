"""Авторские проверки главного случая и границ правила S01"""

from decimal import Decimal as D, localcontext
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r212 import feed
from r212.results.sol_1.api import _economic, _effect, _growth_rule, decision


class TestDecision(unittest.TestCase):
    def test_strict_h_m_at_ten_and_base_blocks(self):
        cases = {c["id"]: c for c in feed.cases()}
        strict = decision(cases["STRICT/H-M"])
        result = strict["levels"]["10"]
        self.assertEqual(result["economic"], "POSITIVE_BELOW_HURDLE")
        self.assertEqual(result["statistical"], "UNKNOWN")
        self.assertEqual(result["statistical_reason"], "NO_INTERVAL_AT_FEE")
        self.assertEqual(
            [D(result["mean_bp"][k]).quantize(D("0.000001")) for k in ("low", "high")],
            [D("0.980381"), D("1.004346")],
        )
        self.assertEqual(
            [D(result["hurdle_gap_usd"][k]).quantize(D("0.01")) for k in ("low", "high")],
            [D("-31694.25"), D("-31455.05")],
        )
        for horizon, expected in (("STRICT", "PRACTICALLY_EQUAL"), ("FLAT", "INCONCLUSIVE")):
            c = cases[f"{horizon}/H-M"]
            result = decision(c)
            for block in ("6", "3", "12"):
                self.assertEqual(result["blocks"][block]["statistical"], c["blocks"][block]["growth_rule"])
                self.assertEqual(result["blocks"][block]["statistical"], expected)
            self.assertEqual(result["levels"]["3"]["statistical"], expected)

    def test_strict_and_weak_inequalities(self):
        delta = feed.DELTA
        negative = delta.copy_negate()
        zero = D(0)
        self.assertEqual(_growth_rule(delta, D(1), delta), "CANDIDATE_ADVANTAGE")
        self.assertEqual(_growth_rule(negative, negative, D(-1)), "CONTROL_ADVANTAGE")
        self.assertEqual(_growth_rule(delta, zero, delta), "INCONCLUSIVE")
        self.assertEqual(_growth_rule(negative, negative, zero), "INCONCLUSIVE")
        self.assertEqual(_growth_rule(zero, negative, D(1)), "INCONCLUSIVE")
        self.assertEqual(_growth_rule(zero, D(-1), delta), "INCONCLUSIVE")
        self.assertEqual(_growth_rule(zero, D(-1), D(1)), "PRACTICALLY_EQUAL")
        self.assertEqual(_economic(zero, zero), "NONPOSITIVE")
        self.assertEqual(_economic(delta, delta), "AT_OR_ABOVE_HURDLE")
        self.assertEqual(_economic(D(1), delta), "UNKNOWN")
        self.assertEqual(_economic(zero, D(1)), "UNKNOWN")

    def test_relative_multipliers_differ_from_cagr_difference(self):
        left, right, start = D(120550), D(120000), D(100000)
        with localcontext() as ctx:
            ctx.prec = 55
            result = _effect(((left, left), (right, right)), 12)
        self.assertEqual((left / start - right / start) * 100, D("0.55"))
        self.assertEqual(D(result["relative_year_pct"]["high"]).quantize(D(".000001")), D(".458333"))
        self.assertEqual(D(result["hurdle_gap_usd"]["high"]), D(-50))
        self.assertEqual(result["economic"], "POSITIVE_BELOW_HURDLE")


if __name__ == "__main__":
    unittest.main()
