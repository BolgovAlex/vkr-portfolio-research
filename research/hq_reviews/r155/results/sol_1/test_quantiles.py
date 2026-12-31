from fractions import Fraction as Q
from itertools import permutations
import unittest

from api import feed, product_cutoffs, quantiles
from run import counts


def example(x, y, unit):
    den = unit**2
    _, adj = feed.summary([a * b for a, b in zip(x, y, strict=True)], den)
    _, ind = feed.summary([a * b for a in x for b in y], den)
    return dict(x=x, y=y, unit=unit, den=den, q_adj=adj, q_ind=ind)


class QuantileTests(unittest.TestCase):
    def test_all_permutations_at_all_ranks(self):
        x, y = (2, 8, 3, 5), (9, 3, 3, 7)
        products = [sorted(a * b for a, b in zip(x, p, strict=True)) for p in permutations(y)]
        aligned = sorted(a * b for a, b in zip(sorted(x), sorted(y), strict=True))
        for i in range(len(x)):
            with self.subTest(rank=i + 1):
                self.assertEqual(
                    product_cutoffs(x, y, i + 1),
                    (min(p[i] for p in products), max(p[i] for p in products), aligned[i]),
                )

    def test_third_product_exactly_at_and_below_limit(self):
        unit = 1 << 1200
        edge = 3 * unit // 4
        clear = example((edge - 1, edge - 1, edge) + (unit,) * 46, (unit,) * 49, unit)
        breach = example((edge - 1,) * 3 + (unit,) * 46, (unit,) * 49, unit)
        observed = quantiles((clear, breach))
        exact = (Q(1, 4), Q(1, 4) + Q(1, unit))
        self.assertEqual(observed, dict(low=exact, high=exact, aligned=exact))
        self.assertEqual(counts((clear, breach))["all_pass"], 1)
        self.assertEqual(counts((clear, breach))["all_fail"], 1)

    def test_same_ranks_miss_worst_and_fractional_step(self):
        margins = (7, 7) + (10,) * 47
        row = example(margins, margins, 10)
        self.assertEqual(quantiles((row,)), dict(low=(Q(0),), high=(Q(3, 10),), aligned=(Q(0),)))
        result = counts((row,))
        self.assertEqual(result["depends"], 1)
        self.assertEqual(result["need_other_for_breach"], 1)
        self.assertEqual(result["aligned_exceeds"], 0)

        def weighted_var(weight):
            losses = (
                (Q(0), (47 * (1 - weight) + 45 * weight) / 49),
                (Q(3, 10), 4 * weight / 49),
                (Q(51, 100), 2 * (1 - weight) / 49),
            )
            total = Q(0)
            for value, mass in losses:
                total += mass
                if total >= Q(19, 20):
                    return value

        self.assertEqual(weighted_var(Q(9, 40)), 0)
        self.assertEqual(weighted_var(Q(9, 40) + Q(1, 1000)), Q(3, 10))


if __name__ == "__main__":
    unittest.main()
