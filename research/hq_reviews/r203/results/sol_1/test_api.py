"""Авторские проверки кассовой границы и раздельных отклонений"""

from pathlib import Path
import sys
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r203 import feed
from r203.results.sol_1 import api


class AllocationTest(unittest.TestCase):
    def test_control_april_cash_and_price_at_revision(self):
        c = next(c for c in feed.cases() if c["id"] == "B/2020-04-30")
        result = api.allocation(c)
        self.assertEqual((result["reserve"], result["slack"]), (22_057_325_213, 226_748_953))
        self.assertEqual(result["known_target_reserve"], 57_756_111_637)
        self.assertEqual(result["shortfall"], 35_472_037_471)
        self.assertEqual((result["cut_count"], result["cut_notional"]), (395, 33_990_030_000))
        self.assertEqual(result["cut"]["exact"], 926_690_000)
        buy = result["lines"]["CUSIP.110122108"]
        sale = result["lines"]["CUSIP.023135106"]
        self.assertEqual((buy["cut_qty"], buy["cut"]["exact"], buy["rejected_qty"]), (112, -122_080_000, 0))
        self.assertEqual((sale["cut_qty"], sale["rejected_qty"], sale["rejected"]["exact"]), (0, -4, 126_520_000))

    def test_missing_limit_preserves_positive_floor_without_reading_future(self):
        plan = feed.plans()["B/2020-01-31"]
        with (
            patch.object(feed, "replies", side_effect=AssertionError("исполнение")),
            patch.object(feed, "endings", side_effect=AssertionError("следующая цена")),
            patch.object(feed, "lines", side_effect=AssertionError("общий срез")),
        ):
            result = api.intent(plan)
        self.assertEqual(result["status"], feed.UNKNOWN)
        self.assertIsNone(result["shortfall"])
        self.assertIs(result["target_affordable"], False)
        self.assertEqual(result["shortfall_lo"], 33_490_391_249)
        self.assertEqual(result["unpriced_buy_limits"], ["CUSIP.704326107"])

    def test_overlap_with_known_and_unknown_values(self):
        c = next(c for c in feed.cases() if c["id"] == "B/2020-02-28")
        rows = api.allocation(c)["lines"]
        x = rows["CUSIP.00206R102"]
        key = "2020-03-31/CUSIP.00206R102"
        self.assertEqual((x["cut_qty"], x["rejected_qty"]), (24, 255))
        self.assertEqual(x["cut"]["coeff"], {key: 24})
        self.assertEqual(x["rejected"]["coeff"], {key: 255})
        self.assertIsNone(x["cut"]["exact"])
        self.assertEqual(x["cut"]["constant"], -845_280_000)

        y = rows["CUSIP.92343V104"]
        self.assertEqual(y["cut"]["exact"], -4_300_000)
        self.assertEqual(y["rejected"]["exact"], -45_580_000)
        self.assertEqual(y["cut_qty"] + y["rejected_qty"], y["n"] - y["q"])

    def test_zero_coefficient_does_not_require_a_price_or_nav(self):
        c = dict(
            reserve=0, slack=0, start=0, end="2020-05-29",
            positions={"TEST": dict(held=1, target=1, sent=0, m=1_000_000, limit=None)},
            fills={}, marks={"TEST": None},
        )
        result = api.allocation(c)
        self.assertEqual(result["cut"], {"constant": 0, "coeff": {}, "exact": 0, "sign": "ZERO"})
        self.assertIsNone(result["cut_bp"])
        self.assertEqual(api._form(0, {"2020-05-29/TEST": 1})["sign"], "UNKNOWN")

    def test_saved_panel_counts_and_extrema(self):
        summary = api.study()["summary"]
        overall = summary["overall"]
        self.assertEqual((overall["n"], overall["position_rows"], overall["valuation_days"]), (36, 666, 756))
        self.assertEqual((overall["shortfall_proved"], overall["known_shortfall"]), (21, 19))
        self.assertEqual((overall["cut_unpriced"], overall["cut_inexact"], overall["overlap_lines"]), (19, 4, 20))
        extrema = summary["cut_extremes"]["decisions"]
        self.assertEqual(extrema["saving"]["amount"], -3_967_650_000)
        self.assertEqual(extrema["loss"]["phase"], "PLAN_CLOSE_3")
        self.assertEqual(extrema["loss"]["amount"], 964_960_000)


if __name__ == "__main__":
    unittest.main()
