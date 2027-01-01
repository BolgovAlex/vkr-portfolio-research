import sys
import unittest
from copy import deepcopy
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from api import project
from r195 import feed


USD = feed.USD
A = "TEST_A"
B = "TEST_B"


def account(old, marks, active, cash, claims=None):
    if claims is None:
        claims = {}
    return {
        "step": 73,
        "cash": cash,
        "old": old,
        "claims": claims,
        "marks": marks,
        "active": active,
        "nav": cash + sum(claims.values()) + sum(q * marks[k] * feed.CENT for k, q in old.items()),
    }


class ProjectTests(unittest.TestCase):
    def test_rounding_fee_and_net_claim_without_cash_credit(self):
        s = account({A: 3, B: 2}, {A: 12345, B: 2500}, [B], 500 * USD, {"72/D/TEST_A": 8 * USD})
        before = deepcopy(s)
        r = project(s, "exit", 100, {A: 2})
        self.assertEqual(s, before)
        self.assertEqual(r["status"], "PASS")
        self.assertEqual(r["rows"][0]["price_cents"], 12222)
        self.assertEqual((r["turnover"], r["slippage"], r["fee"]), (246_900_000, 2_460_000, 73_332))
        self.assertEqual((r["cash"], r["old_claims"], r["sale_claim"]), (500 * USD, 8 * USD, 244_366_668))
        self.assertEqual(r["nav"], s["nav"] - 2 * feed.cost(12345, 100))
        self.assertEqual(r["held"], {A: 1, B: 2})
        self.assertEqual(r["residual"], 0)
        self.assertFalse(r["exit_ok"])
        self.assertTrue(project(s, "caps", 100, {A: 2})["exit_ok"])

    def test_fee_moves_untouched_position_over_ten_percent(self):
        s = account({A: 11, B: 10}, {A: 100, B: 100}, [A, B], 79 * USD)
        self.assertEqual(feed.once(s, "caps"), {A: 1})
        base = project(s, "caps", 0, {A: 1})
        self.assertEqual((base["margin10_x10"], base["fee"]), (-300, 300))
        self.assertFalse(base["admissible"])
        self.assertEqual(base["cash"], 79 * USD)
        topup = project(s, "caps", 0, {A: 1}, deposit=feed.CENT)
        self.assertEqual(topup["margin10_x10"], 9700)
        self.assertEqual(topup["cash"], 79 * USD + feed.CENT)
        self.assertEqual(topup["sale_claim"], base["sale_claim"])
        self.assertTrue(topup["admissible"])

    def test_equality_at_issue_limit_and_independent_total_breach(self):
        names = [f"TEST_{n}" for n in range(9)]
        s = account(dict.fromkeys(names, 1), dict.fromkeys(names, 1000), names, 10 * USD)
        r = project(s, "caps", 10, {})
        self.assertEqual(r["margin10_x10"], 0)
        self.assertTrue(r["issue_ok"])
        self.assertFalse(r["total_ok"])
        self.assertFalse(r["admissible"])

    def test_no_positions_and_no_cash_with_positive_claim(self):
        s = account({}, {A: 100}, [], 0, {"72/S/TEST_A": 250_000})
        r = project(s, "exit", 9999, {})
        self.assertEqual((r["nav"], r["cash"], r["old_claims"]), (250_000, 0, 250_000))
        self.assertTrue(r["admissible"])
        self.assertEqual(r["rows"], [])
        self.assertIsNone(r["slippage_bp"])
        self.assertEqual(r["slippage_reason"], "NO_SALES")

    def test_unknown_is_separate_from_invalid_inputs(self):
        s = account({A: 1}, {A: 100}, [A], 10 * USD)
        unknown = project(s, "caps", 0, None)
        self.assertEqual(unknown["status"], "UNKNOWN")
        self.assertIsNone(unknown["sale_claim"])
        for bp, filled, deposit in ((False, {}, 0), (0, {A: True}, 0), (0, {A: 2}, 0),
                                     (10000, {}, 0), (0, {}, 1)):
            with self.subTest(bp=bp, filled=filled, deposit=deposit):
                with self.assertRaisesRegex(ValueError, "^STOP$"):
                    project(s, "caps", bp, filled, deposit)


if __name__ == "__main__":
    unittest.main()
