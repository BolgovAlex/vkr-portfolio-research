"""Независимые синтетические проверки условных границ"""

from fractions import Fraction
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from frontier import at_price, boundary, coverage, loss


CAP = Fraction(1, 1000)
NA = "NOT_APPLICABLE"


def reference_loss(Q, S, L, k, P):
    proceeds = Fraction(9997, 10000) * (k * P + (Q - k) * L)
    return (Q * S - proceeds) / (Q * S)


class FrontierTests(unittest.TestCase):
    def test_exact_cap_and_previous_cent_for_one_share(self):
        result = boundary(1, 9997, 1, 1)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["min_price"], Fraction(9990))
        self.assertEqual(result["loss_at_min_price"], CAP)
        self.assertEqual(result["min_cents"], 999000)
        self.assertEqual(result["loss_at_min_cent"], CAP)
        self.assertEqual(result["previous_cent"], 998999)
        self.assertEqual(result["previous_cent_status"], "ABOVE_CAP")
        self.assertEqual(
            result["loss_at_previous_cent"],
            reference_loss(1, 9997, 1, 1, Fraction(998999, 100)),
        )
        self.assertGreater(result["loss_at_previous_cent"], CAP)

    def test_fractional_boundary_rounds_up_only_at_cent(self):
        result = boundary(3, 100, 99, 2)
        self.assertEqual(result["loss_at_min_price"], CAP)
        self.assertEqual(result["min_price"], Fraction(27891, 19994) + 99)
        self.assertGreaterEqual(Fraction(result["min_cents"], 100), result["min_price"])
        self.assertLessEqual(result["loss_at_min_cent"], CAP)
        self.assertEqual(result["previous_cent_status"], "ABOVE_CAP")
        self.assertGreater(result["loss_at_previous_cent"], CAP)

    def test_zero_k_at_limit_requires_all_Q_at_same_price(self):
        result = boundary(4, 9997, 9990, 0)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["min_price"], 9990)
        self.assertEqual(result["loss_at_min_price"], CAP)
        self.assertEqual(result["previous_cent_status"], "BELOW_LIMIT")
        self.assertEqual(result["loss_at_previous_cent"], NA)
        fixed = at_price(4, 9997, 9990, 9990)
        self.assertEqual(fixed["min_k"], 0)
        self.assertEqual(fixed["loss_at_min_k"], CAP)
        self.assertEqual(fixed["previous_k"], NA)
        self.assertEqual(loss(4, 9997, 9990, 0, 9990), loss(4, 9997, 9990, 4, 9990))
        self.assertEqual(coverage(4, 0)["status"], "NOT_PROVEN")
        self.assertEqual(coverage(4, 4)["status"], "CONDITIONAL")

    def test_zero_k_impossible_and_at_limit_impossible(self):
        result = boundary(1, 100, 99, 0)
        self.assertEqual(result["status"], "IMPOSSIBLE")
        self.assertEqual(result["min_price"], "IMPOSSIBLE")
        self.assertEqual(result["loss_at_min_price"], NA)
        fixed = at_price(1, 100, 99, 99)
        self.assertEqual(fixed["status"], "IMPOSSIBLE")
        self.assertGreater(fixed["loss_at_best_k"], CAP)

    def test_previous_cent_below_non_cent_limit(self):
        result = boundary(2, 1, Fraction(2001, 2000), 0)
        self.assertEqual(result["min_price"], Fraction(2001, 2000))
        self.assertEqual(result["min_cents"], 101)
        self.assertEqual(result["previous_cent"], 100)
        self.assertEqual(result["previous_cent_status"], "BELOW_LIMIT")
        self.assertEqual(result["loss_at_previous_cent"], NA)

    def test_unknown_insufficient_and_sufficient_depth_are_distinct(self):
        price_result = at_price(2, 100, 100, 100)
        self.assertEqual(price_result["status"], "PASS")
        self.assertLessEqual(loss(2, 100, 100, 0, 100), CAP)
        self.assertEqual(coverage(2, 1)["status"], "NOT_PROVEN")
        self.assertEqual(coverage(2, 2)["status"], "CONDITIONAL")
        self.assertEqual(coverage(2, 3)["status"], "CONDITIONAL")
        self.assertEqual(coverage(2, None)["status"], "UNKNOWN")
        self.assertEqual(coverage(2, None)["total_depth"], "UNKNOWN")
        for depth in (1, 2, None):
            self.assertEqual(coverage(2, depth)["execution_status"], "UNKNOWN")
        too_expensive = at_price(2, 100, 99, 99)
        self.assertEqual(coverage(2, 2)["status"], "CONDITIONAL")
        self.assertEqual(too_expensive["status"], "IMPOSSIBLE")
        self.assertGreater(too_expensive["loss_at_best_k"], CAP)

    def test_invalid_prices_distinguish_zero_and_below_limit(self):
        for P in (0, -1):
            result = at_price(1, 1, 1, P)
            self.assertEqual(result["status"], "BELOW_LIMIT")
            self.assertEqual(result["reason"], "NON_POSITIVE_PRICE")
        result = at_price(1, 1, 1, Fraction(99, 100))
        self.assertEqual(result["status"], "BELOW_LIMIT")
        self.assertEqual(result["reason"], "PRICE_BELOW_LIMIT")

    def test_price_and_quantity_validation(self):
        for bad in (True, False, 1.0, "1", Fraction(1, 1), None):
            with self.subTest(quantity=bad), self.assertRaises(TypeError):
                boundary(bad, 1, 1, 0)
            with self.subTest(k=bad), self.assertRaises(TypeError):
                boundary(1, 1, 1, bad)
            if bad is not None:
                with self.subTest(depth=bad), self.assertRaises(TypeError):
                    coverage(1, bad)
        for bad in (True, 1.0, "1", None):
            for position in range(3):
                values = [1, 1, 1]
                values[position] = bad
                with self.subTest(price=bad, position=position), self.assertRaises(TypeError):
                    at_price(1, *values)
        for q in (0, -1):
            with self.assertRaises(ValueError):
                boundary(q, 1, 1, 0)
        for k in (-1, 2):
            with self.assertRaises(ValueError):
                boundary(1, 1, 1, k)
        for bad in (0, -1):
            with self.assertRaises(ValueError):
                boundary(1, bad, 1, 0)
            with self.assertRaises(ValueError):
                boundary(1, 1, bad, 0)
        with self.assertRaises(ValueError):
            coverage(1, -1)
        with self.assertRaises(ValueError):
            loss(1, 1, 1, 0, 0)
        with self.assertRaises(ValueError):
            loss(1, 1, 1, 0, Fraction(99, 100))

    def test_independent_cent_and_k_enumeration(self):
        for Q in range(1, 5):
            for S in (Fraction(1), Fraction(3, 2)):
                for L in (Fraction(1, 2), Fraction(99, 100), Fraction(1), Fraction(3, 2)):
                    for k in range(Q + 1):
                        with self.subTest(Q=Q, S=S, L=L, k=k):
                            expected = next(
                                (c for c in range(1, 801)
                                 if Fraction(c, 100) >= L
                                 and reference_loss(Q, S, L, k, Fraction(c, 100)) <= CAP),
                                None,
                            )
                            actual = boundary(Q, S, L, k)
                            if expected is None:
                                self.assertEqual(k, 0)
                                self.assertEqual(actual["status"], "IMPOSSIBLE")
                            else:
                                self.assertEqual(actual["status"], "PASS")
                                self.assertEqual(actual["min_cents"], expected)
                                self.assertEqual(
                                    actual["loss_at_min_cent"],
                                    reference_loss(Q, S, L, k, Fraction(expected, 100)),
                                )
                                if actual["previous_cent_status"] == "ABOVE_CAP":
                                    self.assertGreater(actual["loss_at_previous_cent"], CAP)
                                else:
                                    self.assertEqual(actual["previous_cent_status"], "BELOW_LIMIT")
                                    self.assertLess(Fraction(expected - 1, 100), L)

                    prices = (L, L + Fraction(1, 100), S - Fraction(1, 100), S, S + Fraction(1, 100))
                    for P in prices:
                        with self.subTest(Q=Q, S=S, L=L, P=P):
                            actual = at_price(Q, S, L, P)
                            if P < L:
                                self.assertEqual(actual["status"], "BELOW_LIMIT")
                                continue
                            expected = next(
                                (k for k in range(Q + 1) if reference_loss(Q, S, L, k, P) <= CAP),
                                None,
                            )
                            if expected is None:
                                self.assertEqual(actual["status"], "IMPOSSIBLE")
                                self.assertGreater(actual["loss_at_best_k"], CAP)
                            else:
                                self.assertEqual(actual["status"], "PASS")
                                self.assertEqual(actual["min_k"], expected)
                                self.assertEqual(actual["loss_at_min_k"], reference_loss(Q, S, L, expected, P))
                                if expected:
                                    self.assertEqual(actual["previous_k"], expected - 1)
                                    self.assertEqual(actual["loss_at_previous_k"], reference_loss(Q, S, L, expected - 1, P))
                                    self.assertGreater(actual["loss_at_previous_k"], CAP)
                                else:
                                    self.assertEqual(actual["previous_k"], NA)


if __name__ == "__main__":
    unittest.main()
