"""Авторские проверки тарифа, равенства и видимой части"""

from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r186 import feed
from r186.results.sol_3.api import _summary, budget, study


def buy(price):
    vwap = Q(price)
    return dict(
        case_id="TEST", status="FULL", scope="COMPLETE", side="BUY", q_lo=100, q_hi=100,
        signal_mid_usd=Q(100), vwap_usd=vwap, gross_usd=100 * vwap,
        pre_fee_usd=100 * (vwap - 100),
    )


class BudgetTests(unittest.TestCase):
    def test_exact_crossings_and_mixed_base_on_published_cases(self):
        r = study()
        main = r["exact"]["overall"]
        self.assertEqual(main["positive"], 2313)
        self.assertEqual(r["source_cases"], 2592)
        self.assertEqual([x["over"] for x in main["fees"].values()], [20, 57, 2269])
        self.assertEqual([x["crossed"] for x in main["transitions"].values()], [37, 2212, 2249])
        self.assertTrue(all(x["changed_by_mixed_base"] == 0 for x in main["fees"].values()))
        self.assertEqual(r["visible_only"]["positive"], 251)
        self.assertEqual(r["visible_only"]["fees"]["3"]["over"], 69)
        error = r["max_mixed_error"]["10"]
        self.assertEqual(error["case_id"], "AMZN-36000-SELL-500-100-1000")
        self.assertEqual(Q(error["absolute_bp"]), Q(4775, 224260))

    def test_boundary_and_negative_fee_ceiling(self):
        boundary = budget(buy("100"))
        self.assertEqual(boundary["t_by_fee"]["10"], "10")
        self.assertFalse(boundary["over_by_fee"]["10"])
        self.assertEqual(boundary["max_fee_bp"], "10")

        mixed = budget(buy("100.07"))
        self.assertEqual(mixed["mixed_t_by_fee"]["3"], "10")
        self.assertEqual(mixed["t_by_fee"]["3"], "100021/10000")
        self.assertFalse(mixed["mixed_over_by_fee"]["3"])
        self.assertTrue(mixed["over_by_fee"]["3"])
        self.assertEqual(mixed["max_fee_bp"], "30000/10007")

        negative = budget(buy("100.11"))
        self.assertFalse(negative["feasible_zero"])
        self.assertEqual(negative["max_fee_bp"], "-10000/10011")
        self.assertTrue(negative["over_by_fee"]["0"])

    def test_empty_denominators_and_visible_scope(self):
        rows = feed.cases()
        rejected = budget(next(r for r in rows if r["status"] == "REJECT"))
        self.assertIsNone(rejected["max_fee_bp"])
        self.assertIsNone(rejected["feasible_zero"])
        self.assertTrue(all(v is None for v in rejected["t_by_fee"].values()))
        self.assertTrue(all(v is None for v in rejected["over_by_fee"].values()))
        self.assertIsNone(_summary([])["fees"]["3"]["over_share"])
        visible = budget(next(r for r in rows if r["status"] == "UNKNOWN"))
        self.assertEqual(visible["scope"], "VISIBLE_ONLY")
        self.assertIsNotNone(visible["max_fee_bp"])

    def test_incompatible_bases_stop(self):
        r = dict(buy("100.07"), pre_fee_usd=Q(0))
        with self.assertRaisesRegex(ValueError, "^STOP"):
            budget(r)


if __name__ == "__main__":
    unittest.main()
