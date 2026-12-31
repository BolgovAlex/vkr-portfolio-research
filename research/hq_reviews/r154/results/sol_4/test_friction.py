from math import fsum, log, log1p
from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r154 import feed
from r154.results.sol_4 import api, publication, run


def month(slip=0):
    c = (0.01, 0.012, 0.14, 0.14, 0.14, 0.14, 0.14, 0.14)
    zero = (0.0,) * 6
    h = np.asarray([(0.03, -0.02, *zero), (0.04, -0.01, *zero)])
    b = np.asarray([(-0.02, 0.03, *zero), (-0.01, 0.04, *zero)])
    row = feed.decide(feed.envelope(c, 0.1, 0, slip), dict(H=h, B=b))
    actual = (0.07, -0.04, *zero)
    A = row["A"]
    y = {k: feed.change(row["x"][k], actual) / A for k in feed.RULES}
    row.update(ready=True, actual=actual, y=y, net={k: log(A) + log1p(y[k]) for k in feed.RULES})
    return row


class FrictionTests(unittest.TestCase):
    def test_expense_and_buy_budget_are_common_and_repriced(self):
        base, shifted = month(), month(100)
        for row in (base, shifted):
            run._check_envelope(row, feed)
            result = api.friction((row,))
            a, b = row["a"], row["b"]
            expense = a * row["budget"] + b * row["sales"]
            A = 1 - expense
            direct = log(
                (A + feed.change(row["x"]["B"], row["actual"]))
                / (A + feed.change(row["x"]["H"], row["actual"]))
            )
            self.assertAlmostEqual(result["mean"], direct)
            self.assertAlmostEqual(result["expense"], expense)
            self.assertAlmostEqual(result["equity"], fsum(row["x"]["H"]) / A)
            self.assertEqual(result["changed"], 1)
        self.assertAlmostEqual(shifted["a"], 0.01101)
        self.assertAlmostEqual(shifted["b"], 0.01099)
        self.assertLess(shifted["budget"], base["budget"])
        self.assertNotEqual(api.friction((base,))["mean"], api.friction((shifted,))["mean"])

    def test_cash_month_in_denominator(self):
        active = month()
        cash = feed.decide(feed.envelope((), 0.2, 0, 100), {})
        cash.update(actual=(), y=dict.fromkeys(feed.RULES, 0.0),
                    net=dict.fromkeys(feed.RULES, log(cash["A"])))
        result = api.friction((active, cash))
        single = api.friction((active,))
        self.assertEqual(result["mean"], single["mean"] / 2)
        self.assertEqual(result["changed"], 1)
        self.assertEqual(result["equity"], single["equity"] / 2)
        self.assertAlmostEqual(result["expense"], (single["expense"] + cash["b"] * 0.2) / 2)

    def test_strict_inversion_ignores_ties_and_disappearing_caps(self):
        base = dict(
            budget=0.1, caps=(0.1, 0.1, 0.1, 0.0),
            scores=dict(H=(3.0, 2.0, 1.0, 0.0), B=(2.0, 2.0, 1.0, 0.0)),
        )
        shifted = dict(
            budget=0.09, caps=(0.1, 0.1, 0.0, 0.1),
            scores=dict(H=(2.0, 3.0, 4.0, 5.0), B=(3.0, 2.0, 4.0, 5.0)),
        )
        self.assertEqual(run._sensitivity(base, shifted, feed, api),
                         dict(budget=True, caps=True, H_inversion=True, B_inversion=False))
        self.assertEqual(run._sensitivity(base, base, feed, api), dict.fromkeys(run.CAUSES, False))

    def test_vector_difference_uses_maximum_coordinate(self):
        self.assertFalse(api._different((0.0,) * 8, (feed.EPS / 2,) * 8, feed.EPS))
        self.assertTrue(api._different((0.0, 0.0), (0.0, feed.EPS * 2), feed.EPS))

    def test_dense_vectors_do_not_disclose_a_small_complement(self):
        cash = np.arange(48, dtype=float) / 100
        amounts = 0.93 * cash
        amounts[[0, 1, 2, 3]] -= 0.0001
        guard = publication.Disclosure([cash], len(cash))
        self.assertGreaterEqual(publication.support(amounts), 5)
        self.assertFalse(guard.admit(amounts))
        self.assertTrue(guard.admit(np.sin(cash * 13)))

    def test_adjacent_flip_requires_support_of_the_change(self):
        def signed(values):
            return dict(raw=dict(mean=np.asarray(values)))
        left = signed([0.001] * 16)
        sparse = signed([-0.02] + [0.001] * 15)
        all_negative = signed([-0.005] * 16)
        results = {0: left, 1: sparse, 10: all_negative}
        public = {0: dict(mean=run._number(10)), 1: dict(mean=run._number(-3.125)),
                  10: dict(mean=run._number(-50))}
        pairs = run._adjacent(results, public, (0, 1, 10), publication)
        self.assertEqual([p["status"] for p in pairs], ["UNKNOWN", "SAME"])
        self.assertEqual(run._adjacent(results, public, (0, 10), publication)[0]["status"], "FLIP")


if __name__ == "__main__":
    unittest.main()
