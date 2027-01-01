import sys
import unittest
from copy import deepcopy
from itertools import product
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from api import shortfall
from r196 import feed


USD = feed.USD
A, B, C = "TEST_A", "TEST_B", "TEST_C"


def account(old, marks, active, cash):
    return {
        "step": 73,
        "cash": cash,
        "old": old,
        "claims": {},
        "marks": marks,
        "active": active,
        "nav": cash + sum(q * marks[k] * feed.CENT for k, q in old.items()),
    }


def all_executions(s, rule, r, x):
    candidates = {name: [] for name in ("any", "limits", "exit")}
    names = sorted(x)
    for quantities in product(*(range(x[k] + 1) for k in names)):
        filled = {k: q for k, q in zip(names, quantities) if q}
        evaluation = feed.evaluate(s, rule, r, filled)
        key = (sum(x.values()) - sum(quantities), feed.objective(s, filled))
        if not evaluation["ok"]:
            candidates["any"].append((key, filled))
        if min(evaluation["margins"].values()) < 0:
            candidates["limits"].append((key, filled))
        if not evaluation["exit_ok"]:
            candidates["exit"].append((key, filled))
    return {
        name: min(rows, key=lambda row: row[0], default=((None, None), None))
        for name, rows in candidates.items()
    }


class ShortfallTests(unittest.TestCase):
    def test_exact_zero_margin_is_safe_before_two_missing_shares(self):
        s = account({A: 12}, {A: 100}, [A], 88 * USD + 600)
        self.assertEqual(feed.evaluate(s, "caps", 0, {A: 2})["margins"][A], 0)
        r = shortfall(s, "caps", 0, {A: 3})
        self.assertEqual((r["any"]["count"], r["any"]["filled"]), (2, {A: 1}))
        self.assertEqual(r["limits"]["binding"], A)
        self.assertEqual(r["limits"]["change"]["sale_claim"], -1_999_400)
        self.assertEqual(r["limits"]["change"]["nav"], 600)
        self.assertEqual(r["limits"]["change"]["cash"], 0)
        self.assertIsNone(shortfall(s, "caps", 0, {A: 3}, deposit=20 * USD)["any"]["count"])

    def test_miss_in_another_issue_can_break_limit_with_stress_only(self):
        s = account({A: 1, B: 1}, {A: 1000, B: 900}, [A, B], 81_902_700)
        self.assertEqual(feed.evaluate(s, "caps", 100, {B: 1})["margins"][A], 0)
        at_stress = shortfall(s, "caps", 100, {B: 1})
        self.assertEqual(at_stress["limits"]["count"], 1)
        self.assertEqual(at_stress["limits"]["filled"], {})
        self.assertEqual(at_stress["limits"]["binding"], A)
        self.assertEqual(at_stress["limits"]["projection"]["margins"][A], -873_000_000)
        self.assertIsNone(shortfall(s, "caps", 0, {B: 1})["limits"]["count"])

    def test_total_can_fail_without_issue_breach(self):
        names = [f"TEST_{i}" for i in range(9)]
        shares = dict.fromkeys(names, 1)
        s = account(shares, dict.fromkeys(names, 1000), names, 10 * USD + 11 * feed.CENT)
        r = shortfall(s, "caps", 0, shares)
        self.assertEqual((r["limits"]["count"], r["limits"]["reason"]), (9, "TOTAL"))
        self.assertEqual(r["limits"]["filled"], {})
        self.assertTrue(all(v >= 0 for k, v in r["limits"]["projection"]["margins"].items()
                            if k != "TOTAL"))

    def test_separate_exit_and_exact_objective_ties_match_small_enumeration(self):
        s = account({A: 1, B: 1}, {A: 2000, B: 3000}, [B], 50 * USD)
        x = {A: 1, B: 1}
        before = deepcopy((s, x))
        r = shortfall(s, "exit", 100, x)
        self.assertEqual((s, x), before)
        self.assertEqual((r["limits"]["count"], r["limits"]["filled"]), (1, {A: 1}))
        self.assertEqual((r["exit"]["count"], r["exit"]["filled"]), (1, {B: 1}))
        self.assertEqual(r["any"]["filled"], {A: 1})
        bigger = account({A: 7, B: 5, C: 3}, {A: 1100, B: 1700, C: 2300}, [A, C], 250 * USD)
        for state, rule, radius, planned in (
            (s, "exit", 100, x),
            (bigger, "caps", 500, {A: 3, B: 3, C: 2}),
            (bigger, "exit", 100, {A: 3, B: 5, C: 2}),
            (bigger, "exit", 100, {A: 3, B: 3, C: 2}),
        ):
            expected = all_executions(state, rule, radius, planned)
            actual = shortfall(state, rule, radius, planned)
            for name, (key, filled) in expected.items():
                self.assertEqual((actual[name]["count"], actual[name]["filled"]), (key[0], filled))

    def test_unknown_and_invalid_radius_are_distinguished(self):
        s = account({A: 1}, {A: 100}, [A], 10 * USD)
        self.assertEqual(shortfall(s, "caps", 100, None)["status"], "UNKNOWN")
        with self.assertRaisesRegex(ValueError, "^STOP$"):
            shortfall(s, "caps", True, {})


if __name__ == "__main__":
    unittest.main()
