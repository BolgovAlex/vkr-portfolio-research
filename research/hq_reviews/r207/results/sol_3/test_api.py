from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r207 import feed
from r207.results.sol_3 import api


def ample_depth(signal):
    return [
        dict(signal, shares=10_000, delay_ms=delay, arrival_ns=signal["signal_ns"] + delay * 1_000_000,
             q0=5, lo=5, visible_hi=10, hi=15)
        for delay in feed.DELAYS
    ]


class FundingTests(unittest.TestCase):
    def test_exact_funded_payment_and_one_more_share(self):
        p = {
            "side": "BUY", "d": 1, "mid2": 400, "safe": 200, "dollars": 10_003,
            "shares": 5001, "nominal2": 5001 * 400,
        }
        row = api.funding(p)
        self.assertEqual(row["affordable"], 5000)
        self.assertEqual(row["cash_cut"], 1)
        self.assertEqual(row["funded_reserve"], 10_003_000_000)
        self.assertEqual(row["cash_left"], 0)
        self.assertEqual(row["reserve_excess"], 2_000_600)
        self.assertEqual(row["reserve_breach"], "FEE")

    def test_zero_funded_volume_is_not_an_execution(self):
        s = {
            "symbol": "AMZN", "signal_id": "AMZN-0-BUY", "signal_ns": 10,
            "p0": 1_000_000, "safe": 1_000_000, "mid2": 2_000_000, "side": "BUY", "d": 1,
        }
        p = feed.plan(s, "USD10000")
        rows = ample_depth(s)
        original = deepcopy(rows)
        report = api.covered(p, rows)
        self.assertEqual(rows, original)
        self.assertEqual(report["shares"], 1)
        self.assertEqual(report["affordable"], 0)
        self.assertEqual(report["book_status"], "PASS")
        self.assertEqual(report["affordable_status"], "NO_VOLUME")
        self.assertEqual(report["status"], "FAIL")
        self.assertEqual((report["lo"], report["hi"]), (0, 0))

        empty_signal = dict(s, mid2=2_000_002)
        empty = dict(p, **empty_signal, shares=0, nominal2=0)
        self.assertEqual(api.covered(empty, ample_depth(empty_signal))["status"], "NO_VOLUME")

    def test_largest_cash_cut_does_not_make_available_depth_smaller(self):
        key = "INTC-52200-BUY/USD250000"
        p = feed.plans()[key]
        rows = feed.arrivals()[p["signal_id"]]
        result = api.covered(p, rows)
        self.assertEqual((result["shares"], result["affordable"]), (9316, 9308))
        self.assertEqual(result["reserve"], 250_209_640_380)
        self.assertEqual(result["funded_reserve"], 249_994_775_940)
        self.assertEqual(result["cash_left"], 5_224_060)
        self.assertEqual((result["book_lo"], result["book_hi"]), (9316, 9316))
        self.assertEqual((result["lo"], result["hi"]), (9308, 9308))
        self.assertEqual((result["depth_short_lo"], result["depth_short_hi"]), (0, 0))
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(result["affordable_status"], "PASS")

    def test_sell_cash_and_fixed_quantity_are_separate(self):
        ps = feed.plans()
        seller = api.funding(ps["AMZN-36000-SELL/USD250000"])
        self.assertEqual(seller["reserve"], 0)
        self.assertEqual(seller["affordable"], seller["shares"])
        self.assertIsNone(seller["cash_limit"])
        self.assertEqual(seller["sale_receivable"], 249_583_642_438)
        self.assertEqual(seller["cash_from_sale_before_settlement"], 0)
        q = api.funding(ps["AMZN-36000-BUY/Q2000"])
        self.assertEqual(q["affordable"], 2000)
        self.assertIsNone(q["cash_limit"])
        self.assertEqual(q["cash_cut"], 0)
        self.assertGreater(q["reserve"], 0)

    def test_script_reads_funding_before_arrivals_and_no_future_marks(self):
        reader = feed.arrivals
        fund = api.funding
        funded = []

        def funding_at_signal(p):
            funded.append(p["id"])
            return fund(p)

        def arrivals():
            self.assertEqual(len(funded), 360)
            return reader()

        with (
            patch.object(api, "funding", side_effect=funding_at_signal),
            patch.object(feed, "arrivals", side_effect=arrivals),
            patch.object(feed, "marks", side_effect=AssertionError("поздняя оценка")),
        ):
            report = api.study()
        stats = report["summary"]["overall"]
        self.assertEqual(len(report["cases"]), 360)
        self.assertEqual(stats["purchases_with_cash_limit"], 144)
        self.assertEqual((stats["cash_cut_cases"], stats["price_breach"], stats["commission_decisive"]), (99, 79, 20))
        self.assertEqual(stats["cash_only_shortage"], 78)
        self.assertEqual(stats["cash_and_proven_depth_shortage"], 10)
        self.assertEqual(stats["cash_and_uncertain_depth"], 11)
        self.assertEqual(stats["status"], {"PASS": 197, "FAIL": 142, "UNKNOWN": 21})


if __name__ == "__main__":
    unittest.main()
