from pathlib import Path
import sys
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import render, report, ticket
from r206 import feed


ID = "H/2020-06-11"


def plan(start=8_000_000_000):
    return {
        "id": ID, "book": "H", "signal": "2020-06-11", "start": start,
        "budget": start * 25 // 10_000, "common_bp": 67, "reserve": 1_050_315_000, "slack": 1_000_000,
        "orders": {
            "X": {"sent": 10, "m": 10000, "limit": 10500, "common": 10063},
            "Y": {"sent": -20, "m": 10000, "limit": 9500, "common": 9936},
        },
    }


def reply():
    return {
        "id": ID, "execution": "2020-06-12",
        "fills": {
            "X": {"q": 5, "price": 10090, "fee": 151350},
            "Y": {"q": -12, "price": 9945, "fee": 358020},
        },
    }


class EqualTicketTests(unittest.TestCase):
    def test_equal_appointments_without_redistributing_remainder(self):
        with patch.object(feed, "replies", side_effect=AssertionError):
            t = ticket(plan(8_000_000_400))
        self.assertEqual((t["budget"], t["allocation"], t["division_remainder"]), (20000001, 10000000, 1))
        self.assertEqual((t["orders"]["X"]["bound"], t["orders"]["Y"]["bound"]), (10096, 9953))
        self.assertEqual((t["worst"], t["common_worst"]), (19900060, 19998050))
        self.assertEqual((t["reserve"], t["common_reserve"]), (1009902880, 1006601890))
        self.assertNotIn("execution", t)
        self.assertNotIn("q", t["orders"]["X"])
        self.assertIn("предел 100,96 USD", render(t, "X"))

    def test_full_submitted_quantity_cost_and_partial_weight(self):
        r = report(plan(), reply())
        self.assertEqual(r["phase"], "PLAN_CLOSE_3")
        self.assertEqual((r["weight"], r["compatible"], r["common_compatible"]), (1700000000, 500000000, 1200000000))
        self.assertEqual((r["share"], r["common_share"], r["share_delta"]), ("5/17", "12/17", "-7/17"))
        self.assertEqual((r["gained"], r["gained_weight"], r["lost"], r["lost_weight"]), (1, 500000000, 1, 1200000000))
        self.assertEqual(r["orders"]["X"]["comparison"], "GAINED")
        sell = r["orders"]["Y"]
        self.assertEqual((sell["comparison"], sell["required"], sell["cost"]), ("LOST", 11596700, 6958020))
        self.assertLess(sell["cost"], sell["allocation"])
        self.assertGreater(sell["required"], sell["allocation"])
        self.assertIn("Равное OUTSIDE, R205 WITHIN", render(r, "Y"))

    def test_favorable_fill_needs_zero_risk_without_credit_or_reallocation(self):
        r = reply()
        r["fills"]["Y"] = {"q": -12, "price": 10400, "fee": 374400}
        result = report(plan(), r)
        sale = result["orders"]["Y"]
        self.assertEqual((sale["comparison"], sale["required"], sale["allocation"]), ("BOTH", 0, 10000000))
        self.assertLess(sale["cost"], 0)
        self.assertEqual(result["orders"]["X"]["allocation"], 10000000)

    def test_refusals_remain_unknown_under_both_rules(self):
        r = reply()
        r["fills"] = {key: {"q": 0, "price": None, "fee": 0} for key in r["fills"]}
        result = report(plan(), r)
        row = result["orders"]["Y"]
        self.assertEqual((row["comparison"], result["rejected"], result["weight"]), ("REJECTED", 2, 0))
        self.assertIsNone(row["compatible"])
        self.assertIsNone(row["common_compatible"])
        self.assertIsNone(row["required"])
        self.assertIsNone(result["share"])
        self.assertIn("подтвержден нулевой ответ", render(result, "Y"))

    def test_missing_answer_and_overbudget_control_stop(self):
        r = reply()
        del r["fills"]["X"]
        with self.assertRaisesRegex(ValueError, "STOP состав ответа"):
            report(plan(), r)
        p = plan()
        p["orders"]["X"]["common"] = 10500
        with self.assertRaisesRegex(ValueError, "STOP бюджет пакета"):
            ticket(p)


if __name__ == "__main__":
    unittest.main()
