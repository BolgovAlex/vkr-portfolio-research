from copy import deepcopy
from fractions import Fraction as Q
import unittest
from unittest.mock import patch

from api import evaluate, feed, orders, reconstruct
from app import EXAMPLE, display, quote
from run import calculate, section


def synthetic_size(value, cash=Q(1, 20)):
    row = feed.account((0,), (Q(700, value),), (Q(1, 10),), 1 - cash)
    return dict(row, plans=feed.plans(row))


class TestOrders(unittest.TestCase):
    def test_exact_application_payments(self):
        plan = quote(EXAMPLE)
        m = plan["money_usd"]
        self.assertEqual(plan["status"], "FULL")
        self.assertEqual([p["sell"] for p in plan["positions"]], [20, 0, 0, 0])
        self.assertEqual([p["buy_first"] for p in plan["positions"]], [0, 6, 2, 5])
        self.assertEqual([p["buy_second"] for p in plan["positions"]], [0, 9, 4, 7])
        self.assertEqual(plan["positions"][1]["limit_second_usd"], "14.014")
        self.assertEqual(m["first_debit"], "218.218")
        self.assertEqual(m["cash_before_credit"], "21.782")
        self.assertEqual(m["receivable"], "1903.095")
        self.assertEqual(m["cash_after_full_credit"], "1924.877")
        self.assertEqual(m["second_debit_at_limit"], "346.692346")
        self.assertEqual(m["cash_after_second_at_limit"], "1578.184654")
        self.assertEqual(plan["second_before_full_credit"], "STOP")
        self.assertEqual(plan["second_after_full_credit_at_limit"], "READY")
        self.assertIn("условный остаток", display(plan).lower())

    def test_missing_prices_and_exact_units(self):
        old = deepcopy(EXAMPLE)
        old["positions"][0]["price"] = None
        with patch("app.feed.plans") as make:
            plan = quote(old)
            make.assert_not_called()
        self.assertEqual(plan["status"], "STOP")
        self.assertNotIn("money_usd", plan)
        new = deepcopy(EXAMPLE)
        new["positions"][1]["price"] = None
        plan = quote(new)
        self.assertEqual(plan["status"], "PARTIAL")
        self.assertEqual(plan["omitted_new"], ["TEST_A"])
        self.assertEqual(plan["positions"][1]["buy_first"] + plan["positions"][1]["buy_second"], 0)
        new["cash"] = 240.0
        with self.assertRaises(ValueError):
            quote(new)
        new["cash"] = "240.00"
        new["positions"][1]["weight"] = "0.10000000001"
        with self.assertRaises(ValueError):
            quote(new)

    def test_size_switches_none_second_only_and_both(self):
        entries = [
            {"book": "H", "status": "FULL",
             "variants": {str(k): synthetic_size(v)
                          for k, v in zip(feed.SIZES, (6000, 10000, 100000), strict=True)}},
            {"book": "M", "status": "STOP"},
        ]
        result, extra = evaluate(entries)
        self.assertEqual(result, orders(entries))
        self.assertEqual(result["H"]["FULL"]["V"]["none"], 1)
        self.assertEqual(extra["second_only"]["H"]["FULL"]["10000"], 1)
        self.assertEqual(result["H"]["FULL"]["100000"]["both"], 1)
        self.assertEqual(result["H"]["FULL"]["10000"]["full_debit_short"], 1)
        self.assertEqual(result["B"]["PARTIAL"]["100000"]["n"], 0)
        self.assertEqual(extra["size_sensitive"]["H"]["FULL"]["stage_pattern"], 1)

    def test_exact_cash_touch_and_tampered_vector(self):
        z, w = Q(7, 100), Q(1, 10)
        price_with_fee = z * (1 + feed.F)
        for below in (Q(0), Q(1, 10**12)):
            row = feed.account((0,), (z,), (w,), 1 - price_with_fee + below)
            plan = feed.plans(row)["STEP"]
            st = reconstruct(row, plan)
            self.assertEqual(st.second_at_mark > 0, bool(below))
            self.assertEqual(st.first + st.second_at_mark, price_with_fee)
            with self.assertRaises(ValueError):
                reconstruct(row, dict(plan, q=(2,)))

    def test_public_stop_keeps_unknown_result(self):
        with patch("run.feed.panel", return_value=[]):
            payload = calculate("TEST")
        self.assertEqual(payload["status"], "STOP")
        self.assertIsNone(payload["result"])
        self.assertIn("UNKNOWN", section(payload))


if __name__ == "__main__":
    unittest.main()
