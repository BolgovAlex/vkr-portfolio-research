import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r196 import feed
from r196.results.sol_1.api import solve


A, B, C = "TEST_A", "TEST_B", "TEST_C"
USD = feed.USD


def state(cash_cents, shares, marks):
    cash = cash_cents * feed.CENT
    return {
        "step": 73,
        "cash": cash,
        "claims": {},
        "old": shares,
        "active": sorted(shares),
        "marks": marks,
        "nav": cash + sum(shares[k] * marks[k] * feed.CENT for k in shares),
    }


class SolveTest(unittest.TestCase):
    def test_other_issue_and_lexicographic_tie(self):
        s = state(9258, {A: 1, B: 1, C: 1}, {A: 1000, B: 100, C: 100})
        self.assertLess(feed.evaluate(s, "caps", 500, {})["margins"][A], 0)
        self.assertTrue(feed.evaluate(s, "caps", 500, {B: 1})["ok"])
        self.assertTrue(feed.evaluate(s, "caps", 500, {C: 1})["ok"])
        result = solve(s, "caps", 500)
        self.assertTrue(result["optimal"])
        self.assertEqual((result["sells"], result["turnover"], result["loss"]), ({C: 1}, USD, 300))
        at_equality = solve(s, "caps", 500, deposit=2 * feed.CENT)
        self.assertEqual(at_equality["sells"], {})
        self.assertEqual(at_equality["margins"][A], 0)

    def test_lower_expense_breaks_tie_before_quantity_vector(self):
        s = state(45320, {A: 1, B: 2, C: 1}, {A: 5000, B: 500, C: 1000})
        self.assertFalse(feed.evaluate(s, "caps", 500, {B: 1})["ok"])
        self.assertTrue(feed.evaluate(s, "caps", 500, {C: 1})["ok"])
        self.assertTrue(feed.evaluate(s, "caps", 500, {B: 2})["ok"])
        result = solve(s, "caps", 500)
        self.assertEqual((result["sells"], result["turnover"], result["loss"]), ({B: 2}, 10 * USD, 3000))

    def test_positive_nav_from_receivable_after_full_sale(self):
        s = state(0, {A: 1}, {A: 100})
        result = solve(s, "caps", 500)
        self.assertEqual((result["status"], result["sells"]), ("PASS", {A: 1}))
        self.assertGreater(result["margins"]["TOTAL"], 0)

    def test_main_radius_on_saved_caps_and_exit(self):
        rows = {key: (s, rule, r, base) for key, s, rule, r, base in feed.cases()
                if key in ("H/none/caps/0", "H/none/caps/100", "H/none/exit/100")}
        s, rule, r, base = rows["H/none/caps/0"]
        self.assertEqual(solve(s, rule, r)["sells"], base)
        s, rule, r, base = rows["H/none/caps/100"]
        self.assertFalse(feed.evaluate(s, rule, r, base)["ok"])
        result = solve(s, rule, r)
        self.assertEqual((result["sells"], result["turnover"], result["loss"]),
                         ({A: 2, B: 1}, 119_800_000, 145_907))
        s, rule, r, base = rows["H/none/exit/100"]
        self.assertEqual(solve(s, rule, r)["sells"], base)

    def test_unavailable_state_and_invalid_radius(self):
        s = state(900, {A: 1}, {A: 100})
        result = solve({**s, "marks": None}, "caps", 100)
        self.assertEqual((result["status"], result["optimal"], result["sells"]),
                         ("UNKNOWN", False, None))
        with self.assertRaisesRegex(ValueError, "^STOP "):
            solve(s, "caps", True)


if __name__ == "__main__":
    unittest.main()
