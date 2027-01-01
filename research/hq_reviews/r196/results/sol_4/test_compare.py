"""Авторские проверки строгих границ и свидетелей переоценки"""

from fractions import Fraction
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r196 import feed
from r196.results.sol_4.api import MODELS, compare, study


def state(marks, cash_usd, active=None):
    cash = cash_usd * feed.USD
    return {
        "step": 72, "cash": cash, "claims": {}, "old": dict.fromkeys(marks, 1),
        "active": list(marks) if active is None else active, "marks": marks,
        "nav": cash + sum(marks.values()) * feed.CENT,
    }


def margin(report, witness):
    values = {
        k: Fraction(price * feed.CENT * report["held"][k], feed.DEN)
        for k, price in witness["prices_cents_x10000"].items()
    }
    equity = sum(values.values())
    nav = report["nav"] - report["equity"] + equity
    key = witness["constraint"]
    return feed.DEN * (4 * nav - 5 * equity if key == "TOTAL" else nav - 10 * values[key])


class CompareTests(unittest.TestCase):
    def test_exact_issue_boundary_and_first_tick(self):
        s = state({"TEST_A": 1000}, 90)
        result = compare(s, "caps", 10, {}, 9 * feed.CENT)
        for m, first in (("independent", 11), ("common", 11), ("ticks", 20)):
            with self.subTest(model=m):
                report = result[m]
                self.assertEqual(report["issue_margin"], 0)
                self.assertTrue(report["ok"])
                self.assertEqual(report["first_bad_bp"], first)
                self.assertEqual(margin(result, report["issue_witness"]), 0)
                self.assertLess(margin(result, report["first_bad_witness"]), 0)
                self.assertTrue(compare(s, "caps", first - 1, {}, 9 * feed.CENT)[m]["ok"])
                self.assertFalse(compare(s, "caps", first, {}, 9 * feed.CENT)[m]["ok"])

    def test_total_boundary_and_equal_prices_on_grid(self):
        s = state({f"TEST_{i}": 400 for i in range(16)}, 20)
        result = compare(s, "caps", 2500, {})
        for m, first in (("independent", 2501), ("common", 2501), ("ticks", 2525)):
            self.assertTrue(result[m]["ok"])
            self.assertEqual(result[m]["total_margin"], 0)
            self.assertEqual(result[m]["first_bad_bp"], first)
            self.assertEqual(result[m]["first_bad_witness"]["constraint"], "TOTAL")
            self.assertLess(margin(result, result[m]["first_bad_witness"]), 0)
        self.assertEqual(result["independent"]["issue_margin"], result["ticks"]["issue_margin"])
        self.assertGreater(result["common"]["issue_margin"], result["independent"]["issue_margin"])

    def test_exit_and_empty_positions(self):
        result = compare(state({"TEST_A": 500}, 100, []), "exit", 100, {})
        for model in MODELS:
            self.assertTrue(result[model]["limits_ok"])
            self.assertFalse(result[model]["ok"])
            self.assertEqual(result[model]["first_bad_bp"], 0)
            self.assertEqual(result[model]["first_bad_witness"]["constraint"], "EXIT")
        empty = compare(state({}, 100), "caps", 9999, {})
        for model in MODELS:
            self.assertTrue(empty[model]["ok"])
            self.assertIsNone(empty[model]["issue_margin"])
            self.assertIsNone(empty[model]["first_bad_bp"])

    def test_missing_and_invalid_values(self):
        s = state({}, 100)
        self.assertEqual(compare(s, "caps", 10, None)["status"], "UNKNOWN")
        self.assertEqual(compare(s, "caps", None, {})["status"], "UNKNOWN")
        for r, deposit in ((True, 0), (10000, 0), (100, True), (100, 1)):
            with self.subTest(r=r, deposit=deposit):
                with self.assertRaisesRegex(ValueError, "^STOP$"):
                    compare(s, "caps", r, {}, deposit)

    def test_saved_panel(self):
        output = study()
        reports, summary = output["cases"], output["summary"]
        self.assertEqual(len(reports), 72)
        self.assertEqual(summary["overall"]["false_common_to_independent"], 3)
        self.assertEqual(summary["overall"]["false_ticks_to_independent"], 0)
        self.assertEqual(summary["plans_with_delayed_tick_breach"], 12)
        plan = summary["first_bad_by_plan"]["H/full/caps"]
        self.assertEqual(plan["first_bad_bp"], {"independent": 108, "common": 639, "ticks": 111})
        self.assertEqual(plan["false_ticks_bp"], {"first": 108, "last": 110})
        b = reports["B/full/caps/500"]
        self.assertFalse(b["independent"]["ok"])
        self.assertTrue(b["common"]["ok"])
        self.assertFalse(b["ticks"]["ok"])
        self.assertEqual(b["independent"]["issue_witness"]["constraint"], "TEST_G")
        self.assertEqual(margin(b, b["independent"]["issue_witness"]), -553853710000)


if __name__ == "__main__":
    unittest.main()
