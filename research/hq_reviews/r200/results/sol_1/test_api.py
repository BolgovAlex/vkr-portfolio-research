"""Авторские проверки текущего экрана и парного разложения TEST"""

from copy import deepcopy
from fractions import Fraction
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r200 import feed
from r200.results.sol_1 import api


def _panel(mode, phase):
    state = feed.sample("B", mode, phase)
    return api.panel(state, feed.frame(state))


class LimitsPanelTest(unittest.TestCase):
    def test_close_pair_and_realized_range(self):
        full = _panel("full", "close")
        guard = _panel("guard", "close")
        self.assertEqual(full["status"], "STOP")
        self.assertEqual(guard["status"], "PASS")
        old, new = full["facts"], guard["facts"]
        self.assertEqual(old["margin10_x10"], -6_806_456)
        self.assertEqual(new["margin10_x10"], 25_414_259)
        pair = api._compare(old, new)
        self.assertEqual(
            [pair[k] for k in ("quantity_x10", "capital_x10", "leader_x10", "margin10_delta_x10")],
            [30_500_000, 1_720_715, 0, 32_220_715],
        )
        self.assertTrue(new["stress"]["ok"])
        self.assertEqual(new["stress"]["max_integer_bp"], 174)
        observed = new["repricing"]
        self.assertFalse(observed["within_radius"])
        self.assertEqual(len(observed["out_of_range"]), 7)
        self.assertEqual(observed["moves"]["TEST_A"], "1/100")
        self.assertNotIn("TEST_A", observed["out_of_range"])

    def test_buys_use_leader_change_and_holdings(self):
        old = _panel("full", "buys")["facts"]
        new = _panel("guard", "buys")["facts"]
        pair = api._compare(old, new)
        self.assertEqual(pair["reference_leader"], "TEST_H")
        self.assertEqual(pair["guarded_leaders"], ["TEST_C"])
        self.assertEqual(pair["leader_x10"], -15_000_000)
        self.assertEqual(pair["margin10_delta_x10"], 37_570_715)
        self.assertFalse(old["stress"]["ok"])
        self.assertTrue(new["stress"]["ok"])
        self.assertIsNone(new["repricing"])

    def test_sales_reveals_small_breach_without_opening_later_state(self):
        state = feed.sample("B", "half", "sales")
        view = feed.frame(state)
        before = deepcopy((state, view))
        with (
            patch.object(feed, "frame", side_effect=AssertionError("повторная сборка")),
            patch.object(feed, "sample", side_effect=AssertionError("другой этап")),
        ):
            result = api.panel(state, view)
            with self.assertRaisesRegex(ValueError, "^STOP "):
                api.panel(state, dict(view, phase="close"))
        self.assertEqual((state, view), before)
        self.assertEqual(result["status"], "STOP")
        self.assertIs(feed.validate_panel(result), result)
        self.assertEqual(result["facts"]["protection"]["status"], "STOP")
        self.assertEqual(result["facts"]["breach10"], ["TEST_A", "TEST_B"])
        self.assertIsNone(result["facts"]["repricing"])
        self.assertIn(["Запас до 10%", "-0,0012997 USD"], result["metrics"])

    def test_stress_touch_and_one_micro_below(self):
        equity = feed.USD
        for nav, safe in ((10_090_000, True), (10_089_999, False)):
            with self.subTest(nav=nav):
                positions = {"TEST_NEW": {"value": equity, "margin10_x10": nav - 10 * equity}}
                stress, issues = api._stress(equity, positions, 8 * nav - 10 * equity)
                self.assertEqual(stress["ok"], safe)
                self.assertEqual(stress["max_integer_bp"], 100 if safe else 99)
                self.assertEqual(stress["limiting"], ["TEST_NEW"])
                self.assertEqual(issues["TEST_NEW"], Fraction(0) if safe else Fraction(-1, 10))

    def test_cash_only_close_has_no_observed_price_changes(self):
        state = {"model": "M", "book": {"history": [{"marks": {}}]}, "close": {}}
        now = dict(
            nav=feed.USD, equity=0, largest=[], margin10_x10=feed.USD,
            margin80_x10=8 * feed.USD, breach10=[], breach80=False,
        )
        view = dict(
            model="M", phase="close",
            limits={"close": dict(now, before_repricing=now, repricing=0)},
            account={"holdings": {}, "marks": {}},
            protection={"status": "PASS", "radius_bp": 100, "deposit": 0},
        )
        result = api.panel(state, view)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["columns"], [])
        self.assertEqual(result["facts"]["stress"]["max_integer_bp"], 9999)
        self.assertIsNone(result["facts"]["repricing"]["within_radius"])


if __name__ == "__main__":
    unittest.main()
