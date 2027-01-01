from fractions import Fraction
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r205 import feed
from r205.results.sol_4 import api


class SignalOnly(dict):
    def __getitem__(self, key):
        if key in {"execution", "fills"}:
            raise AssertionError("Прочитан будущий ответ")
        return super().__getitem__(key)


class TickTest(unittest.TestCase):
    def test_exact_costs_and_both_rounding_directions(self):
        plan = SignalOnly({
            "orders": {
                "BUY": {"sent": 9, "m": 10_000, "limit": 10_500},
                "SELL": {"sent": -2, "m": 1_000, "limit": 950},
                "STRICT": {"sent": 3, "m": 10_000, "limit": 10_096},
            },
        })
        with patch.object(feed, "replies", side_effect=AssertionError):
            orders = api.ticks(plan, 100)["orders"]
        buy, sell = orders["BUY"], orders["SELL"]
        self.assertEqual([buy[k] for k in api.RULES], [10_096, 10_100, 10_097])
        self.assertEqual(buy["excess_bp"]["nearest"], "291/10000")
        self.assertEqual(buy["excess_micros"]["nearest"], 2_619)
        self.assertEqual(buy["excess_micros"]["no_fee"], 272_700)
        self.assertEqual([sell[k] for k in api.RULES], [991, 990, 990])
        self.assertEqual(sell["excess_micros"]["nearest"], 5_940)
        self.assertTrue(all(orders["STRICT"]["old_limit_binding"].values()))
        self.assertEqual(orders["STRICT"]["excess_micros"], dict.fromkeys(api.RULES, 0))
        self.assertEqual((api._nearest(Fraction(3, 2)), api._nearest(Fraction(-3, 2))), (2, -2))

    def test_block_known_refusal_and_missing_price(self):
        orders = {"BUY": {"sent": 4, "m": 1, "limit": 1}, "SELL": {"sent": -2, "m": 5, "limit": 4}}
        c = {
            "orders": orders, "book": "B", "signal": "2020-06-11", "execution": "2020-06-12",
            "fills": {"BUY": {"q": 4, "price": 1, "fee": 12}, "SELL": {"q": 0, "price": None, "fee": 0}},
        }
        limits = api.ticks(c, 0)["orders"]["BUY"]
        self.assertIsNone(limits["bound"])
        self.assertEqual(limits["excess_micros"], {"bound": None, "no_fee": 12, "nearest": 12})
        result = api.diagnostic(c, 0)
        self.assertEqual(result["phase"], "PLAN_CLOSE_3")
        self.assertEqual(result["orders"]["BUY"]["changed_by"], ["no_fee", "nearest"])
        self.assertEqual(result["orders"]["SELL"]["compatibility"], dict.fromkeys(api.RULES, "REJECTED"))
        self.assertEqual(result["orders"]["SELL"]["changed_by"], [])
        self.assertEqual(result["orders"]["SELL"]["cost_micros"], 0)

        c["fills"]["BUY"]["price"] = None
        result = api.diagnostic(c, 0)
        self.assertEqual(result["orders"]["BUY"]["weight"], 4 * feed.CENT)
        self.assertEqual(result["orders"]["BUY"]["compatibility"]["bound"], "UNKNOWN")
        c["fills"]["BUY"]["price"] = -1
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.diagnostic(c, 0)

    def test_published_key_numbers_and_archive_price_crossing(self):
        result = api.study()
        cases = result["cases"]
        self.assertEqual(len(cases), 36)
        summary = result["summary"]
        self.assertEqual(summary["primary_status"], "FAIL")
        base = summary["by_budget"]["100"]
        self.assertEqual(sum(r["plans"]["orders"] for r in base.values()), 431)
        self.assertEqual(sum(r["fills"] for r in base.values()), 409)
        self.assertEqual(sum(r["refused"] for r in base.values()), 22)
        self.assertEqual(base["B"]["share"], "68658019/89000399")
        for book in feed.BOOKS:
            row = base[book]
            self.assertEqual(row["top_dates"][0]["key"], "2020-11-02")
            self.assertEqual(row["status_changes"]["no_fee"]["rows"], 2)
            self.assertEqual(row["status_changes"]["nearest"]["rows"], 1)
        self.assertEqual(sum(r["plans"]["alternatives"]["nearest"]["over_budget"] for r in base.values()), 214)

        key, security = "B/2020-06-30", "CUSIP.278642103"
        plan = cases[key]["ticks"]["orders"][security]
        reply = cases[key]["diagnostic"]["orders"][security]
        self.assertEqual((plan["bound"], plan["no_fee"], plan["nearest"], reply["price"]), (5295, 5297, 5296, 5296))
        self.assertEqual(reply["rate_bp"], "525888/5245")
        self.assertEqual(reply["weight"], 7_710_150_000)
        self.assertEqual(plan["excess_micros"]["nearest"], 204_036)
