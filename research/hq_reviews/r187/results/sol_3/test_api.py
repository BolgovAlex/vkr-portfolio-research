"""Авторские проверки резерва, отмены и денежной границы видимой части"""

from copy import deepcopy
from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r187 import feed
from r187.results.sol_3.api import cash, study


class CashTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tasks = {t["task_id"]: t for t in feed.tasks()}

    def test_reserved_premium_requires_one_passing_limit(self):
        r = study()
        self.assertEqual(r["tasks"], 288)
        result = r["buy"]["overall"]
        self.assertEqual(result["status_counts"], {"PASS": 116, "FAIL": 11, "UNKNOWN": 17})
        self.assertEqual(result["without_verified"], 28)
        self.assertEqual(result["positive_premiums"], 17)
        self.assertEqual(Q(result["premium"]["maximum_usd"]), Q("300.09"))
        self.assertEqual([x["premium"]["count"] for x in r["buy"]["by_size"].values()], [35, 33, 24, 24])
        max_premium = r["examples"]["max_premium"]
        self.assertEqual((max_premium["task_id"], max_premium["passing_offset"]),
                         ("MSFT-36000-BUY-10000", 10))
        self.assertIsNone(r["examples"]["no_verified_limit"]["premium_usd"])
        self.assertEqual(Q(r["sell_pending"]["COMPLETE"]["positive"]["maximum_usd"]), Q("447285.774"))

    def test_confirmed_buy_and_zero_fill_release(self):
        full = cash(self.tasks["MSFT-36000-BUY-10000"])["by_offset"]["10"]
        at_arrival = full["cases"]["0"]
        self.assertEqual(Q(full["reserve_usd"]), Q("309292.76"))
        self.assertEqual(Q(at_arrival["paid_usd"]), Q("309105.60387"))
        self.assertEqual(Q(at_arrival["released_usd"]), Q("187.15613"))
        self.assertEqual(at_arrival["available_usd"], at_arrival["released_usd"])
        self.assertTrue(at_arrival["final_cash_known"])

        rejected = cash(self.tasks["AMZN-45000-BUY-100"])["by_offset"]["0"]
        case = rejected["cases"]["1000"]
        self.assertEqual(case["paid_usd"], "0")
        self.assertEqual(case["released_usd"], rejected["reserve_usd"])
        self.assertEqual(case["available_usd"], rejected["reserve_usd"])

    def test_visible_remainder_is_not_confirmed_cash(self):
        task = self.tasks["AMZN-36000-BUY-2000"]
        view = cash(task)["by_offset"]["10"]
        case = view["cases"]["1000"]
        self.assertEqual(case["scope"], "VISIBLE_ONLY")
        self.assertEqual(Q(case["paid_usd"]), Q("275225.742960"))
        self.assertEqual(Q(case["available_usd"]), Q("174048.999040"))
        self.assertFalse(case["final_cash_known"])
        self.assertEqual(feed.outcome(task["orders"][10][-1]), feed.UNKNOWN)

    def test_sale_receivable_does_not_increase_cash_and_bad_ledger_stops(self):
        task = self.tasks["AMZN-36000-SELL-100"]
        saved = deepcopy(task)
        view = cash(task)["by_offset"]["0"]
        self.assertEqual(task, saved)
        case = view["cases"]["0"]
        self.assertEqual(Q(case["pending_usd"]), Q("22410.2749"))
        self.assertEqual((view["reserve_usd"], case["paid_usd"], case["available_usd"], case["released_usd"]),
                         ("0", "0", "0", "0"))
        wrong = deepcopy(task)
        row = wrong["orders"][0][0]
        row["final_settled_usd"] = row["final_unsettled_usd"]
        with self.assertRaisesRegex(ValueError, "^STOP"):
            cash(wrong)

        wrong = deepcopy(task)
        del wrong["orders"][0][0]["delay_ms"]
        with self.assertRaisesRegex(ValueError, "^STOP"):
            cash(wrong)


if __name__ == "__main__":
    unittest.main()
