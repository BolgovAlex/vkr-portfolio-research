"""Авторские проверки предельного размера и строгой денежной границы"""

from pathlib import Path
import sys
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r207 import feed
from r207.results.sol_1 import api


def _case(key):
    return next(c for c in feed.cases() if c["id"] == key)


def _synthetic(mid2, dollars, limits):
    p = {
        "signal_id": "TEST-BUY", "symbol": "TEST", "side": "BUY", "d": 1,
        "mid2": mid2, "p0": max(1, mid2 // 2), "safe": max(1, mid2 // 2), "signal_ns": 0,
    }
    rows = [
        dict(p, delay_ms=d, arrival_ns=d * 10**6, shares=feed.LIMIT, q0=0,
             lo=lo, visible_hi=hi, hi=hi)
        for d, (lo, hi) in zip(feed.DELAYS, limits)
    ]
    n = 200 * dollars // mid2
    return dict(p, shares=n, dollars=dollars, nominal2=n * mid2, arrivals=rows)


class CapacityTest(unittest.TestCase):
    def test_amzn_same_capacity_for_two_fixed_nominals(self):
        small = api.capacity(_case("AMZN-36000-BUY/USD10000"))
        large = api.capacity(_case("AMZN-36000-BUY/USD100000"))
        self.assertEqual((small["shares"], small["status"]), (44, feed.PASS))
        self.assertEqual((small["sure"], small["possible"], small["sure_delays"]), (100, 372, [100]))
        self.assertEqual((large["sure"], large["possible"]), (100, 372))
        self.assertEqual((large["sure2"], large["possible2"]), (4_485_200, 16_684_944))
        self.assertEqual((large["shares"], large["status"], large["cut_min"]), (445, feed.FAIL, 345))
        self.assertEqual(large["dollar"]["sure"], {"max_usd": 22_650, "first_excluded_usd": 22_651})
        self.assertEqual(large["dollar"]["possible"], {"max_usd": 83_648, "first_excluded_usd": 83_649})

    def test_exact_dollar_contact_and_different_binding_delays(self):
        limits = [(52, 52), (50, 59), (51, 53)]
        before = api.capacity(_synthetic(2000, 509, limits))
        at = api.capacity(_synthetic(2000, 510, limits))
        above_possible = api.capacity(_synthetic(2000, 530, limits))
        self.assertEqual(before["dollar"]["sure"], {"max_usd": 509, "first_excluded_usd": 510})
        self.assertEqual(before["dollar"]["possible"], {"max_usd": 529, "first_excluded_usd": 530})
        self.assertEqual((before["sure_delays"], before["possible_delays"]), ([100], [0]))
        self.assertEqual((before["shares"], before["status"]), (50, feed.PASS))
        self.assertEqual((at["shares"], at["status"], at["cut_min"]), (51, feed.UNKNOWN, 1))
        self.assertEqual((above_possible["shares"], above_possible["status"]), (53, feed.FAIL))

    def test_one_share_can_have_no_positive_whole_dollar_input(self):
        result = api.capacity(_synthetic(99, 1, [(1, 2)] * 3))
        self.assertEqual((result["sure"], result["possible"], result["shares"]), (1, 2, 2))
        self.assertEqual(result["dollar"]["sure"], {"max_usd": None, "first_excluded_usd": 1})

    def test_grid_censoring_and_snapshot_size(self):
        c = _case("AMZN-43200-SELL/Q2000")
        result = api.capacity(c)
        self.assertEqual((result["sure"], result["possible"]), (1035, 10_000))
        self.assertTrue(result["censored"])
        self.assertFalse(result["sure_at_limit"])
        self.assertIsNone(result["dollar"]["possible"]["first_excluded_usd"])

        wrong = dict(c, arrivals=[dict(row, shares=c["shares"]) for row in c["arrivals"]])
        with self.assertRaisesRegex(ValueError, "^STOP "):
            api.capacity(wrong)

    def test_saved_panel_without_opening_later_marks(self):
        with patch.object(feed, "marks", side_effect=AssertionError("следующая цена")):
            result = api.study()
        s = result["summary"]
        self.assertEqual((len(result["cases"]), s["signals"], s["censored"], s["sure_at_limit"]), (360, 72, 45, 43))
        self.assertEqual(s["overall"]["status"], {"PASS": 275, "FAIL": 53, "UNKNOWN": 32})
        group = s["by_symbol_side"]["INTC"]["BUY"]
        self.assertEqual(group["first_share_not_sure"], 8508)
        self.assertEqual(group["dollar"]["sure"]["first_excluded_usd"], 232_652)


if __name__ == "__main__":
    unittest.main()
