"""Авторские проверки радиуса, ценового шага и исходного превышения"""

from decimal import Decimal
from fractions import Fraction
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r195 import feed
from r195.results.sol_4.api import cushion, study


def state(marks, old, cash_usd, active=None):
    cash = cash_usd * feed.USD
    return {
        "step": 72,
        "cash": cash,
        "claims": {},
        "old": old,
        "active": list(marks) if active is None else active,
        "marks": marks,
        "nav": cash + sum(qty * marks[k] * feed.CENT for k, qty in old.items()),
    }


def stressed(report, key, r):
    witness = report["witnesses"][key]
    values = {
        name: amount * (1 + r if name in witness["up"] else 1 - r)
        for name, amount in report["held_value"].items()
    }
    equity = sum(values.values())
    nav = report["fixed_cash_and_claims"] + equity
    margin = 8 * nav - 10 * equity if key == "TOTAL" else nav - 10 * values[key]
    return nav, margin


class CushionTests(unittest.TestCase):
    def test_total_binds_at_exactly_a_quarter(self):
        marks = {f"TEST_{i}": 400 for i in range(16)}
        s = state(marks, dict.fromkeys(marks, 1), 20)
        result = cushion(s, "caps", 10, {})
        radius = Fraction(**result["radius_exact"])
        self.assertEqual(radius, Fraction(1, 4))
        self.assertEqual(result["binding"], ["TOTAL"])
        self.assertTrue(result["attained"])
        self.assertEqual(stressed(result, "TOTAL", radius), (100 * feed.USD, 0))
        self.assertLess(stressed(result, "TOTAL", radius + Fraction(1, 1000))[1], 0)

    def test_issue_ties_and_domain_at_one_with_exit_separate(self):
        marks = {"TEST_A": 500, "TEST_B": 500}
        s = state(marks, dict.fromkeys(marks, 1), 90, ["TEST_A"])
        result = cushion(s, "exit", 10, {})
        self.assertEqual(result["status"], "PASS")
        self.assertFalse(result["exit_ok"])
        self.assertEqual(result["binding"], ["TEST_A", "TEST_B", "DOMAIN"])
        self.assertEqual(Fraction(**result["radius_exact"]), 1)
        self.assertEqual(stressed(result, "TEST_A", Fraction(1)), (100 * feed.USD, 0))
        empty = cushion(state({}, {}, 10), "caps", 10, {})
        self.assertEqual(empty["binding"], ["DOMAIN"])
        self.assertIsNone(empty["slippage_bp"])
        self.assertTrue(empty["attained"])

    def test_commission_and_tick_can_break_a_different_position(self):
        s = state({"TEST_A": 1000, "TEST_B": 10000}, {"TEST_A": 10, "TEST_B": 1}, 800)
        sale = {"TEST_A": 1}
        result = cushion(s, "caps", 10, sale)
        self.assertEqual(result["status"], "BREACH")
        self.assertIsNone(result["radius"])
        self.assertEqual(result["breaches"], ["TEST_B"])
        self.assertEqual((result["slippage"], result["fee"], result["margin10_x10"]), (10000, 2997, -12997))
        self.assertEqual(Decimal(result["slippage_bp"]), 10)
        self.assertEqual(cushion(s, "caps", 10, sale, feed.CENT)["status"], "BREACH")
        self.assertEqual(cushion(s, "caps", 10, sale, 2 * feed.CENT)["status"], "PASS")

    def test_missing_and_invalid_values(self):
        s = state({}, {}, 100)
        self.assertEqual(cushion(s, "caps", 10, None)["status"], "UNKNOWN")
        self.assertEqual(cushion({**s, "marks": None}, "caps", 10, {})["status"], "UNKNOWN")
        for bp, deposit in ((True, 0), (10, True), (10, 1), (10000, 0)):
            with self.subTest(bp=bp, deposit=deposit):
                with self.assertRaisesRegex(ValueError, "^STOP$"):
                    cushion(s, "caps", bp, {}, deposit)

    def test_published_once_comparison(self):
        output = study()
        self.assertEqual(len(output["cases"]), 54)
        self.assertTrue(all(x["status"] == "PASS" and x["exit_ok"] for x in output["cases"].values()))
        case = output["cases"]["B/half/caps/10"]
        r = Fraction(**case["radius_exact"])
        self.assertEqual(r, Fraction(303061, 61706250))
        self.assertEqual(case["binding"], ["TEST_B"])
        self.assertEqual(stressed(case, "TEST_B", r)[1], 0)
        self.assertLess(stressed(case, "TEST_B", r + Fraction(1, 1_000_000))[1], 0)
        tick = output["cases"]["B/full/caps/10"]
        self.assertEqual(tick["sales"]["TEST_C"]["price_cents"], 305)
        self.assertEqual((tick["slippage"], tick["fee"]), (0, 915))
        self.assertEqual(output["summary"]["no_fill_control"]["caps"]["issue_breach"], 8)


if __name__ == "__main__":
    unittest.main()
