from copy import deepcopy
from fractions import Fraction as Q
import unittest
from unittest.mock import patch

from api import actions, feed
from app import EXAMPLE, display, quote
from run import calculate, section


def synthetic(account, day, book="H"):
    return dict(account, day=day, book=book, plans={100: feed.package(account, 100)})


class TestActions(unittest.TestCase):
    def test_action_and_date_denominators(self):
        buy = feed.account((0,), (Q(1, 20),), (Q(1, 10),), Q(94, 100), ((Q(1, 25), 0),))
        sale = feed.account((1,), (Q(1, 20),), (0,), 0, ((Q(1, 25), 0),))
        outside = feed.account((), (), (), Q(1, 10), ((Q(1, 25), Q(1, 10)),))
        rows = [synthetic(buy, "TEST_A"), synthetic(buy, "TEST_A"),
                synthetic(sale, "TEST_A"), synthetic(outside, "TEST_B")]
        found = actions(rows)
        self.assertEqual(found["H"]["LIMIT"]["100"], dict(
            n=4, passed=4, actions=3, buys=2, dates=1, sales_only=1, pending=2, empty=1
        ))
        self.assertEqual(found["H"]["TARGET"]["100"], dict(
            n=4, passed=1, actions=0, buys=0, dates=0, sales_only=0, pending=0, empty=1
        ))
        self.assertEqual(found["M"]["LIMIT"]["0"]["n"], 0)

    def test_inclusive_touch(self):
        row = feed.account((), (), (), 0, ((Q(100, 1009), Q(1, 10)),))
        packet = feed.package(row, feed.PRIMARY)
        self.assertEqual(feed.radius(row, packet, "TARGET"), Q(1, 100))
        self.assertFalse(feed.failures(row, packet, "TARGET", 100))
        self.assertEqual(feed.failures(row, packet, "TARGET", 101), {"frozen"})
        grid = actions([synthetic(row, "TEST_X")])["H"]["TARGET"]
        self.assertEqual(grid["100"]["empty"], 1)
        self.assertEqual(grid["500"]["passed"], 0)

    def test_training_cash_and_explicit_limit(self):
        report = quote(EXAMPLE)
        cash = report["cash_usd"]
        self.assertEqual(report["base_usd"], "2262")
        self.assertEqual(report["status"], "PASS")
        self.assertEqual(report["mode"], "TARGET")
        self.assertEqual(cash["first_debit"], "202.202")
        self.assertEqual(cash["before_credit"], {"min": "37.798", "max": "127.798"})
        self.assertEqual(cash["second_debit_at_limit"], "376.752376")
        self.assertEqual(cash["receivable"], "1903.095")
        self.assertEqual(cash["after_second_at_limit"], {"min": "1564.140624", "max": "1654.140624"})
        self.assertEqual(report["second_before_full_credit"], "STOP")
        self.assertEqual(report["second_after_full_credit_at_limit"], "READY")
        self.assertEqual(report["orders"][1]["limit_second_usd"], "14.014")
        fixture = deepcopy(EXAMPLE)
        fixture["frozen"][0]["weight"] = "0"
        denied = quote(fixture)
        self.assertEqual(denied["status"], "STOP")
        self.assertEqual(denied["failures"], {"TARGET": ["frozen"], "LIMIT": []})
        self.assertNotIn("orders", denied)
        accepted = quote(fixture, "LIMIT")
        self.assertTrue(accepted["target_departure"])
        self.assertEqual(accepted["status"], "PASS")
        self.assertIn("ОТСТУПЛЕНИЕ ОТ ЦЕЛИ", display(accepted))
        self.assertEqual(set(accepted["frozen"][0]), {"id","upper_usd","weight","basis"})

    def test_missing_bound_blocks_before_account(self):
        for field in ("basis", "upper_usd"):
            fixture = deepcopy(EXAMPLE)
            del fixture["frozen"][0][field]
            with patch("app.feed.account") as start, patch("app.feed.package") as plan:
                with self.assertRaises(ValueError):
                    quote(fixture, "LIMIT")
                start.assert_not_called()
                plan.assert_not_called()

    def test_unknown_new_mark_does_not_make_an_order(self):
        fixture = deepcopy(EXAMPLE)
        fixture["positions"][1]["price"] = None
        report = quote(fixture)
        self.assertEqual(report["base_usd"], "2262")
        self.assertEqual(report["omitted_new"], ["TEST_A"])
        self.assertNotIn("TEST_A", [p["id"] for p in report["orders"]])
        fixture["positions"][1]["quantity"] = 1
        with self.assertRaises(ValueError):
            quote(fixture)

    def test_public_stop_preserves_unknown(self):
        with patch("run.feed.panel", return_value=[]):
            payload = calculate("TEST")
        self.assertEqual(payload["status"], "STOP")
        self.assertIsNone(payload["result"])
        self.assertIn("UNKNOWN", section(payload))


if __name__ == "__main__":
    unittest.main()
