import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r195 import feed
from r195.results.sol_1.api import frontier


A = "TEST_A"
B = "TEST_B"
C = feed.CENT
USD = feed.USD


def state(cash_cents, old, active, marks=None):
    if marks is None:
        marks = {name: 100 for name in old}
    cash = cash_cents * C
    nav = cash + sum(q * marks[name] * C for name, q in old.items())
    return {
        "step": 72, "cash": cash, "old": old, "claims": {},
        "marks": marks, "active": active, "nav": nav,
    }


class FrontierTest(unittest.TestCase):
    def test_equal_marks_and_exact_limit(self):
        s = state(799, {B: 1, A: 1}, [A, B])
        points = frontier(s, "caps", 10)["points"]
        self.assertEqual(points, [
            {"deposit": 0, "turnover": 2 * USD, "sells": {A: 1, B: 1}},
            {"deposit": C, "turnover": 0, "sells": {}},
        ])
        self.assertEqual(list(points[0]["sells"]), [A, B])
        self.assertEqual(s["nav"] + points[1]["deposit"], 10 * USD)
        self.assertLess(s["nav"] + points[1]["deposit"] - C, 10 * USD)

    def test_exit_cost_rounds_up_by_one_cent(self):
        s = state(800, {A: 1, B: 1}, [A])
        caps = frontier(s, "caps", 0)
        self.assertEqual(caps["points"], [{"deposit": 0, "turnover": 0, "sells": {}}])
        points = frontier(s, "exit", 0)["points"]
        self.assertEqual(points, [
            {"deposit": 0, "turnover": 2 * USD, "sells": {A: 1, B: 1}},
            {"deposit": C, "turnover": USD, "sells": {B: 1}},
        ])
        self.assertEqual(feed.cost(100, 0), 300)
        self.assertLess(s["nav"] - feed.cost(100, 0), 10 * USD)
        self.assertGreaterEqual(s["nav"] + C - feed.cost(100, 0), 10 * USD)

    def test_skips_turnovers_that_raise_required_deposit(self):
        s = state(20_000, {A: 1, B: 100}, [A, B], {A: 10_000, B: 100})
        points = frontier(s, "caps", 9_999)["points"]
        self.assertEqual(points[-1], {"deposit": 600 * USD, "turnover": 0, "sells": {}})
        self.assertEqual(points[-2], {"deposit": 59_188 * C, "turnover": 112 * USD, "sells": {A: 1, B: 12}})
        self.assertEqual(points[0], {"deposit": 0, "turnover": 178 * USD, "sells": {A: 1, B: 78}})

    def test_initial_total_limit_missing_input_and_boolean_bp(self):
        s = state(100, {A: 10}, [A])
        self.assertEqual(frontier(s, "caps", 10)["reason"], "INITIAL_TOTAL_LIMIT")
        self.assertEqual(frontier({**s, "marks": None}, "caps", 10)["reason"], "MISSING_INPUT")
        with self.assertRaisesRegex(ValueError, "^STOP "):
            frontier(s, "caps", False)

    def test_saved_h_none_and_full(self):
        saved = {key: (s, rule, bp) for key, s, rule, bp in feed.cases() if key.startswith("H/")}
        self.assertEqual(frontier(*saved["H/none/caps/10"])["points"], [
            {"deposit": 0, "turnover": 20_200_000, "sells": {A: 2}},
            {"deposit": 9_040_000, "turnover": 10_100_000, "sells": {A: 1}},
            {"deposit": 110_030_000, "turnover": 0, "sells": {}},
        ])
        self.assertEqual(frontier(*saved["H/full/exit/10"])["points"], [
            {"deposit": 0, "turnover": 78_530_000, "sells": {"TEST_C": 1, "TEST_F": 2}},
            {"deposit": 11_430_000, "turnover": 75_480_000, "sells": {"TEST_F": 2}},
        ])


if __name__ == "__main__":
    unittest.main()
