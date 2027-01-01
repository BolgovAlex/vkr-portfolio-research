"""Авторские проверки точной ничьей, строгого знака и весов R133"""

from dataclasses import replace
from decimal import Decimal
from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r194 import feed
from r194.results.sol_4.api import _distance, _tie_shift, _weighted, timing


def fraction(record):
    return Q(record["numerator"]) / Q(record["denominator"])


class TimingTests(unittest.TestCase):
    def test_multiple_donors_and_last_partial_transfer(self):
        for sign in (-1, 1):
            values = [Q(sign * x) for x in (9, 8, 7, -1)]
            mean, weights, receiver, sent, reverse, kind = _tie_shift(values)
            self.assertEqual(mean, Q(sign * 23, 4))
            self.assertEqual(receiver, 3)
            self.assertEqual(sent, [(0, Q(1, 4)), (1, Q(1, 4)), (2, Q(1, 8))])
            self.assertEqual(weights, [0, 0, Q(1, 8), Q(7, 8)])
            self.assertEqual(_distance([Q(1, 4)] * 4, weights), Q(5, 8))
            self.assertEqual(_weighted(weights, values), 0)
            self.assertTrue(reverse)
            self.assertEqual(kind, "REVERSIBLE")

    def test_boundary_tie_does_not_allow_a_strict_reversal(self):
        _, weights, receiver, sent, reverse, kind = _tie_shift([Q(2), Q(0), Q(0)])
        self.assertEqual(receiver, 1)
        self.assertEqual(sent, [(0, Q(1, 3))])
        self.assertEqual(weights, [0, Q(2, 3), Q(1, 3)])
        self.assertFalse(reverse)
        self.assertEqual(kind, "TIE_ONLY")

    def test_impossible_and_initial_tie(self):
        _, weights, _, sent, reverse, kind = _tie_shift([Q(1), Q(3)])
        self.assertIsNone(weights)
        self.assertEqual(sent, [])
        self.assertFalse(reverse)
        self.assertEqual(kind, "TIE_IMPOSSIBLE")
        _, weights, _, sent, reverse, kind = _tie_shift([Q(-1), Q(1)])
        self.assertEqual(weights, [Q(1, 2)] * 2)
        self.assertEqual(sent, [])
        self.assertFalse(reverse)
        self.assertEqual(kind, "ALREADY_TIED")

    def test_saved_panel_and_exact_witness(self):
        books = feed.books()
        left, right = books["B"], books["M"]
        result = timing(left, right)
        self.assertEqual(result["full_year_ends"]["strict_sign_changes_single_vs_equal"], 6)
        for j, rounded in ((22, "0.0434660974"), (23, "0.0438216140")):
            with self.subTest(j=j):
                row = result["ends"][str(j)]
                self.assertLess(Decimal(row["single"]), 0)
                self.assertGreater(Decimal(row["equal"]), 0)
                self.assertEqual(Decimal(row["moved"]).quantize(Decimal("0.0000000001")), Decimal(rounded))
                witness = row["tie_witness"]
                p = [Q(1, j)] * j
                q = p[:]
                k = witness["receiver"]
                for i in witness["full_donors"]:
                    q[i] -= p[i]
                    q[k] += p[i]
                part = witness["partial_donor"]
                if part is not None:
                    amount = fraction(part["exact_weight_removed"])
                    q[part["i"]] -= amount
                    q[k] += amount
                differences = [feed.growth(left, i, j) - feed.growth(right, i, j) for i in range(j)]
                self.assertEqual(k, 0)
                self.assertEqual(_weighted(q, differences), 0)
                self.assertEqual(_distance(p, q), fraction(row["moved_exact"]))
                self.assertEqual(row["focus"]["plateaus"][0]["i"], [4, 5, 6, 7, 8])
                reversal = row["focus"]["strict_reversal_example"]
                self.assertGreater(Decimal(reversal["moved"]), Decimal(row["moved"]))
                self.assertLess(Decimal(reversal["gap"]), 0)

        broken = (*left[:-1], replace(left[-1], nav=Q(0)))
        with self.assertRaisesRegex(ValueError, "^STOP$"):
            timing(broken, right)


if __name__ == "__main__":
    unittest.main()
