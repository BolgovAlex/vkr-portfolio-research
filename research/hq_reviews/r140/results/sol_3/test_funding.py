"""Денежный потолок и целый остаток"""

from fractions import Fraction as F
import unittest

from api import BUY, SELL, V, funding
from run import residual_share


def example():
    return dict(
        kind="MIXED", amounts=(2, 1), unit=(F(4, V), F(9, V)),
        individual=(F(8, V), F(9, V)), goals=(F(8, V), F(9, V)),
        basket=F(9, V), buy=(2,),
        state=dict(C=F(1003, V), e=F(2000, V), prices=(F(4), F(9), F(100)),
                   delta=(-2, -1, 10)),
    )


class FundingTests(unittest.TestCase):
    def test_a_larger_count_can_retain_less_value(self):
        result = funding(example(), "strict")
        self.assertEqual(result["open_value"] * V, 17)
        self.assertEqual(result["lower"] * V, 8)
        self.assertEqual(result["upper"] * V, 9)
        self.assertTrue(all(isinstance(value, F) for value in result.values()))
        self.assertEqual(result["cash"] * V, F("0.999"))
        self.assertEqual(result["pending_min"] * V, 2009 * (1 - SELL))
        self.assertEqual(result["pending_max"] * V, 2017 * (1 - SELL))
        self.assertEqual((result["pending_max"] - result["pending_min"]) * V, 8 * (1 - SELL))
        # Один лот по 9 USD достигает потолка, две акции по 4 USD дают больше штук
        self.assertLess(result["lower"], result["upper"])

    def test_row_equality_and_risk_mode(self):
        t = example()
        t["goals"] = (F(4, V) - F(1, V * 100), F(9, V))
        strict, risk = (funding(t, mode) for mode in ("strict", "risk"))
        self.assertEqual(strict["lower"] * V, 9)
        self.assertEqual(risk["lower"] * V, 8)
        self.assertEqual(strict["upper"], risk["upper"])
        self.assertEqual(strict["cash"], risk["cash"])

    def test_separate_sale_fee_and_pending_reuse(self):
        t = example()
        result = funding(t, "strict")
        separate_fee = F(999, 1_000_000) * F(2017, V)
        self.assertGreater(result["cash"], 0)
        self.assertLess(result["cash"] - separate_fee, 0)
        t["state"]["C"] = F(1000, V)
        deficient = funding(t, "strict")
        self.assertEqual(deficient["cash"] * V, -1000 * BUY)
        self.assertLess(deficient["cash"], 0)
        self.assertGreater(deficient["cash"] + deficient["pending_min"], 0)


class DisclosureTests(unittest.TestCase):
    def test_one_date_between_upper_and_lower_blocks_mean(self):
        rows = [dict(open_value=F(1), lower=F(i, 10), upper=F(i, 10)) for i in range(1, 8)]
        self.assertEqual(residual_share(rows)["mean_lower_share"], "0.400000")
        rows[0]["upper"] += F(1, 100)
        self.assertEqual(residual_share(rows)["status"], "SUPPRESSED")
        self.assertIsNone(residual_share(rows)["mean_lower_share"])


if __name__ == "__main__":
    unittest.main()
