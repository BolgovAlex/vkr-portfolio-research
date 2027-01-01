"""Авторские проверки точного допуска на счетах TEST."""

from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r199 import feed
from r199.results.sol_1 import api


def state(cash, marks, old, buys, claims=0):
    nav = cash + claims + sum(marks[k] * q * feed.CENT for k, q in old.items())
    return dict(step=72, cash=cash, claims=claims, marks=marks, nav=nav, old=old, buys=buys)


def joint_cap():
    old = {f"TEST_O{i}": 1 for i in range(8)}
    marks = {name: 900 for name in old}
    marks.update(TEST_O7=600, TEST_A=600, TEST_B=500, TEST_C=400)
    buys = {name: [1, marks[name]] for name in ("TEST_A", "TEST_B", "TEST_C")}
    return state(31 * feed.USD, marks, old, buys)


class ProtectionTest(unittest.TestCase):
    def test_primary_exact_package(self):
        _, s, r = next(case for case in feed.cases() if case[0] == "B/full/100")
        original = deepcopy(s)
        requested = feed.initial(s)
        result = api.solve(s, r)
        after = feed.evaluate(s, r, result["buys"])

        self.assertTrue(result["optimal"])
        self.assertTrue(after["ok"])
        self.assertEqual(result["turnover"], 582_250_000)
        self.assertEqual(result["reserve"], 582_764_777)
        self.assertEqual(-feed.objective(s, requested)[0] - result["turnover"], 69 * feed.USD)
        self.assertEqual(
            {k: requested[k] - result["buys"][k] for k in requested if requested[k] != result["buys"][k]},
            {"TEST_C": 1, "TEST_E": 1, "TEST_G": 1, "TEST_H": 1},
        )
        self.assertEqual(s, original)

    def test_total_cap_beats_removing_most_expensive(self):
        s = joint_cap()
        initial = feed.evaluate(s, 0, feed.initial(s))
        self.assertEqual({k for k, value in initial["margins"].items() if value < 0}, {"TOTAL"})
        self.assertTrue(feed.evaluate(s, 0, {"TEST_B": 1, "TEST_C": 1})["ok"])
        self.assertFalse(feed.evaluate(s, 0, {"TEST_A": 1, "TEST_B": 1})["ok"])

        result = api.solve(s, 0)
        self.assertTrue(result["optimal"])
        self.assertEqual(result["buys"], {"TEST_A": 1, "TEST_C": 1})
        self.assertEqual(result["turnover"], 10 * feed.USD)

    def test_ties_use_reserve_then_sorted_quantities(self):
        s = state(
            10_100_000,
            {"TEST_A": 1000, "TEST_B": 1000, "TEST_C": 1000},
            {},
            {"TEST_C": [1, 1001], "TEST_B": [1, 1001], "TEST_A": [1, 1002]},
            claims=100 * feed.USD,
        )
        self.assertTrue(feed.evaluate(s, 0, {"TEST_A": 1})["ok"])
        result = api.solve(s, 0)
        self.assertTrue(result["optimal"])
        self.assertEqual(result["buys"], {"TEST_C": 1})
        self.assertEqual(result["reserve"], 10_013_003)

    def test_inherited_cap_with_overlap_and_inclusive_boundary(self):
        s = state(9 * feed.USD, {"TEST_A": 100}, {"TEST_A": 1}, {"TEST_A": [2, 100]})

        at_boundary = api.solve(s, 0)
        self.assertTrue(at_boundary["optimal"])
        self.assertEqual((at_boundary["buys"], at_boundary["turnover"], at_boundary["reserve"]), ({}, 0, 0))
        self.assertEqual(at_boundary["margins"]["TEST_A"], 0)

        breach = api.solve(s, 1)
        self.assertEqual(breach["status"], "PASS")
        self.assertFalse(breach["feasible"])
        self.assertFalse(breach["optimal"])
        self.assertIsNone(breach["buys"])
        self.assertLess(breach["empty_margins"]["TEST_A"], 0)

    def test_exhausted_budget_keeps_optimum_unknown(self):
        with patch.object(api, "MAX_BOXES", 0):
            result = api.solve(joint_cap(), 0)
        self.assertEqual((result["status"], result["reason"]), ("UNKNOWN", "SEARCH_BUDGET"))
        self.assertFalse(result["optimal"])
        self.assertIsNone(result["buys"])


if __name__ == "__main__":
    unittest.main()
