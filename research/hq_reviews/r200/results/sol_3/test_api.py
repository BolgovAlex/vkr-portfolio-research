from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r200 import feed
from r200.results.sol_3.api import panel, study


class MoneyPanelTests(unittest.TestCase):
    def test_sales_reserves_are_alternatives_and_phase_has_no_future(self):
        reader = feed.previous._doc

        def early(key):
            self.assertIn(key, ("plan", "sales"))
            return reader(key)

        with patch.object(feed.previous, "_doc", early):
            plan = feed.sample("B", None, "plan")
            sales = feed.sample("B", "full", "sales")
            plan_view, sales_view = feed.frame(plan), feed.frame(sales)
        with (
            patch.object(feed.previous, "_doc", side_effect=AssertionError("документ")),
            patch.object(feed, "read", side_effect=AssertionError("чтение файла")),
        ):
            before = panel(plan, plan_view)
            report = panel(sales, sales_view)

        self.assertIsNone(before["facts"]["sale_pending"])
        self.assertIsNone(before["facts"]["protected_reserve"])
        facts = report["facts"]
        self.assertEqual(report["status"], "PASS")
        self.assertEqual((facts["reserve"], facts["protected_reserve"]), (651_835_492, 582_764_777))
        self.assertEqual((facts["free"], facts["protected_free"]), (118_164_508, 187_235_223))
        self.assertEqual(facts["reserve_released_by_protection"], 69_070_715)
        self.assertEqual(facts["cash"], 770_000_000)
        self.assertEqual(facts["sale_pending"], 119_844_036)
        self.assertEqual(facts["change"]["nav"], -155_964)
        self.assertIsNone(facts["spent"])
        self.assertIsNone(facts["earned"])
        self.assertFalse(facts["paid_claims"])
        self.assertEqual(feed.validate_panel(report), report)

    def test_stop_keeps_known_money_and_does_not_invent_protected_reserve(self):
        s = feed.sample("B", "half", "sales")
        view = feed.frame(s)
        report = panel(s, view)
        self.assertEqual(report["status"], "STOP")
        f = report["facts"]
        self.assertEqual((f["cash"], f["sale_pending"], f["claims"]), (
            770_000_000, 9_987_003, 29_987_003,
        ))
        self.assertEqual(f["free"], 770_000_000)
        self.assertIsNone(f["protected_free"])
        self.assertIsNone(f["protected_reserve"])
        unknown = panel(s, dict(view, protection=None))
        self.assertEqual(unknown["status"], "UNKNOWN")
        self.assertEqual(unknown["facts"]["cash"], f["cash"])

    def test_empty_purchase_has_no_payment_row(self):
        s = feed.sample("B", "half", "buys")
        report = panel(s, feed.frame(s))
        self.assertEqual(report["facts"]["spent"], 0)
        self.assertEqual(report["facts"]["reserve"], 0)
        self.assertEqual(report["facts"]["cash"], 770_000_000)
        self.assertFalse(any(row[1] == "Оплата с комиссией" for row in report["rows"]))

    def test_close_releases_reserve_and_posts_old_claim_once(self):
        s = feed.sample("B", "guard", "close")
        view = feed.frame(s)
        original = deepcopy((s, view))
        report = panel(s, view)
        self.assertEqual((s, view), original)
        f = report["facts"]
        self.assertEqual(f["spent"], 582_764_777)
        self.assertEqual(f["cash"], 207_235_223)
        self.assertEqual(f["free"], f["cash"])
        self.assertEqual(f["reserve"], 0)
        self.assertIsNone(f["protected_reserve"])
        self.assertEqual(f["paid_claims"], {"71/D/TEST_B": 20_000_000})
        self.assertNotIn("71/D/TEST_B", f["open_claims"])
        self.assertEqual(f["open_claims"]["72/D/TEST_A"], 275_000)
        self.assertEqual(f["claims"], 120_119_036)
        self.assertEqual(f["change"], {
            "cash": 20_000_000, "equity": 1_810_000, "claims": -19_725_000, "nav": 2_085_000,
        })
        self.assertIn(["Шаг 71", "Дивиденды TEST_B", "20,00", "Зачислено при закрытии шага 72"], report["rows"])
        self.assertIn(["Шаг 72", "Дивиденды TEST_A", "0,275", "Срок зачисления неизвестен"], report["rows"])
        conflicting = dict(view, wallet=dict(view["wallet"], free=f["free"] - 1))
        with self.assertRaisesRegex(ValueError, "^STOP"):
            panel(s, conflicting)

    def test_three_pairs_and_exact_bridge(self):
        result = study()
        self.assertEqual(len(result["cases"]), 36)
        self.assertEqual(sum(row["status"] == "STOP" for row in result["cases"].values()), 6)
        self.assertTrue(all(set(row) == {"status", "facts"} for row in result["cases"].values()))
        pairs = result["comparison"]["pairs"]
        for model in ("H", "B"):
            d = pairs[model]["delta"]
            self.assertEqual((d["reserve"], d["spent"]), (-69_070_715, -69_070_715))
            self.assertEqual(d["after_buys"]["nav"], 70_715)
            self.assertEqual(d["at_close"], {
                "cash": 69_070_715, "equity": -67_350_000, "claims": 0, "nav": 1_720_715,
            })
        self.assertEqual(pairs["B"]["schedule"]["guard"]["cash_at_close"], 207_235_223)
        self.assertTrue(all(value == 0 for value in pairs["M"]["delta"]["at_close"].values()))


if __name__ == "__main__":
    unittest.main()
