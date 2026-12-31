"""Авторские проверки на вымышленных платежах и порогах"""

from fractions import Fraction as Q
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r153 import feed
from api import EPS, FEE, Payment, funding
from run import coverage_targets, summarize, write


class FundingTests(unittest.TestCase):
    def test_commission_breaks_cash_boundary(self):
        opening = buys = Q(1, 20)
        sales = Q(1, 4)
        no_fee = Payment(opening, buys, sales)
        with_fee = Payment(opening, (1 + FEE) * buys, (1 - FEE) * sales)
        self.assertTrue(no_fee.permits(0))
        self.assertFalse(with_fee.permits(0))
        self.assertTrue(with_fee.permits(Q(1, 4995)))
        edge = with_fee.threshold()
        self.assertEqual(with_fee.opening + edge * with_fee.net_sales - with_fee.required, -EPS)
        self.assertTrue(with_fee.permits(edge))
        self.assertFalse(with_fee.permits(edge - Q(1, 10**12)))

    def test_no_sales_and_full_shortfall(self):
        self.assertEqual(Payment(Q(1, 10), Q(1, 10), Q(0)).threshold(), 0)
        self.assertIsNone(Payment(Q(0), Q(1, 100), Q(0)).threshold())
        self.assertIsNone(Payment(Q(1, 10), Q(1, 2), Q(3, 10)).threshold())

    def test_ordered_pair_thresholds_and_unattainable_coverage(self):
        tiers = (Q(0), Q(1, 4), Q(1, 2), Q(1, 2), Q(3, 4), None)
        grid = {0: 1, 25: 2, 50: 4, 75: 5, 100: 5}
        result = coverage_targets(tiers, grid)
        self.assertEqual(result[0], dict(target_pct=50, active_months=6, required_pairs=3, status="OK",
                                         lower_pct=25, upper_pct=50))
        self.assertEqual(result[1]["status"], "STOP")
        self.assertEqual(result[2]["status"], "STOP")
        self.assertIsNone(result[2]["lower_pct"])

    def test_pair_counts_and_public_schema_at_fixed_sizes(self):
        c = (0.10,) * 8 + (0.0, 0.0)
        w = dict(V=c, E=(0.08,) * 10)
        state = dict(day=0, end=1, ready=True, c=c, e=0.1, w=w,
                     points={k: feed.point(c, 0.1, w[k]) for k in ("V", "E")}, y=object())
        held = dict(day=1, end=2, ready=False, c=(), e=0.3, w=dict(V=(), E=()),
                    points={k: feed.point((), 0.3, ()) for k in ("V", "E")}, y=object())
        data = (state, held)
        expected = funding(data)
        self.assertEqual(expected["0"], dict(V=2, E=1, both=1, active_both=0))
        self.assertEqual(expected["25"], dict(V=2, E=2, both=2, active_both=1))
        result = summarize(data, (0, 1, 2), 1)
        self.assertEqual(result["scope"], dict(months=2, active=1, changed_active=1))
        self.assertEqual(result["coverage_targets"][-1]["upper_pct"], 25)
        self.assertEqual(result["coverage"][6]["changed_both"], 1)
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp)
            write(out, result)
            saved = json.loads((out / "summary.json").read_text())
            self.assertTrue(all(type(v) is int for row in saved["coverage"] for k, v in row.items() if k != "scope"))
            self.assertTrue(all(row["lower_pct"] in (0, 25, 50, 75, 100, None)
                                and row["upper_pct"] in (0, 25, 50, 75, 100, None)
                                for row in saved["coverage_targets"]))
            self.assertNotIn("net_sales", (out / "summary.json").read_text())


if __name__ == "__main__":
    unittest.main()
