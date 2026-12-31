"""Только вымышленные множители и искусственные проверки порога"""

import sys
import unittest
from fractions import Fraction
from itertools import permutations
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r155 import feed
from r155.results.astra.api import _extremes, bounds
from r155.results.astra.run import aggregate, summarize


def violations(x, y, den, perm):
    return sum(Fraction(x[i] * y[j], den) < Fraction(3, 4) for i, j in enumerate(perm))


def fixture(active):
    # Один низкий множитель в первом блоке и три в другом
    x = (75,) + (100,) * 48
    y = (90,) * 3 + (100,) * 46
    if active:
        x = (75,) * 3 + (100,) * 46
    adjacent = [a * b for a, b in zip(x, y, strict=True)]
    products = [a * b for a in x for b in y]
    bad_adj, q_adj = feed.summary(adjacent, 10000)
    bad_ind, q_ind = feed.summary(products, 10000)
    return dict(x=x, y=y, unit=100, den=10000, bad_adj=bad_adj, bad_ind=bad_ind,
                q_adj=q_adj, q_ind=q_ind)


class TestBounds(unittest.TestCase):
    def test_brute_force_with_ties(self):
        for x, y in (
            ((75, 100, 100, 100, 100), (90, 100, 100, 100, 100)),
            ((90, 50, 80, 50, 80), (100, 75, 90, 80, 90)),
            ((100, 100, 100), (75, 75, 75)),
            ((75, 75, 75), (99, 99, 99)),
            ((88, 110, 75, 90), (101, 100, 75, 99)),
            ((75,), (100,)),
        ):
            n = len(x)
            hits = [violations(x, y, 10000, p) for p in permutations(range(n))]
            lo, hi, best, worst = _extremes(x, y, 10000)
            self.assertEqual((lo, hi), (min(hits), max(hits)))
            for p, count in ((best, lo), (worst, hi)):
                self.assertEqual(sorted(p), list(range(n)))
                self.assertEqual(violations(x, y, 10000, p), count)

    def test_loss_of_guarantee_and_fractional_threshold(self):
        x = (75, 100, 100, 100, 100)
        y = (90, 100, 100, 100, 100)
        lo, hi, best, worst = _extremes(x, y, 10000)
        self.assertEqual((lo, hi), (0, 1))
        self.assertEqual(sum(a * b < 7500 for a in x for b in y), 1)
        # Смесь 3/4 лучшей и 1/4 худшей связей дает ровно 5% нарушений
        mass = [[Fraction(3 * (best[i] == j) + (worst[i] == j), 20)
                 for j in range(5)] for i in range(5)]
        for row in [*mass, *zip(*mass)]:
            self.assertEqual(sum(row), Fraction(1, 5))
        self.assertEqual(mass[0][0], Fraction(1, 20))

    def test_sixty_month_example(self):
        # На третьем и пятьдесят восьмом месяцах падение, иначе капитал неизменен
        from math import prod

        months = [Fraction(1)] * 60
        months[2], months[57] = Fraction(3, 4), Fraction(7, 8)
        blocks = tuple(prod(months[i:i + 6]) for i in range(55))
        x = tuple((8 * v).numerator for v in blocks[:49])
        y = tuple((8 * v).numerator for v in blocks[6:])
        self.assertEqual(x, (6,) * 3 + (8,) * 46)
        self.assertEqual(y, (8,) * 46 + (7,) * 3)
        self.assertEqual(violations(x, y, 64, range(49)), 0)
        self.assertEqual(sum(a * b < 48 for a in x for b in y), 9)
        self.assertEqual(_extremes(x, y, 64)[:2], (0, 3))
        self.assertLess(Fraction(9, 2401), Fraction(1, 20))
        self.assertGreater(Fraction(3, 49), Fraction(1, 20))

    def test_integer_precision_and_exact_contact(self):
        u = 1 << 1400
        row = dict(x=(3*u - 1, 3*u, 3*u + 1), y=(u, u, u), den=(2*u)**2)
        self.assertEqual(bounds([row]), {"low": (1,), "high": (1,)})

    def test_main_count_and_api(self):
        easy, hard = fixture(False), fixture(True)
        rows = tuple(dict(hard if i < 17 else easy, t=i + 60) for i in range(199))
        self.assertEqual(bounds(rows), {"low": (0,) * 199, "high": (3,) * 17 + (1,) * 182})
        totals, split = summarize("H", rows)
        self.assertEqual(totals["independent_pass"], 199)
        self.assertEqual(totals["always_pass"], 182)
        self.assertEqual(totals["independent_unprotected"], 17)
        self.assertEqual(split["independent_only"], 17)
        self.assertEqual(totals["never_pass"], 0)
        self.assertAlmostEqual(totals["pct_independent"], 1700 / 199)
        self.assertTrue(aggregate({book: rows for book in feed.BOOKS})["primary_exists"])

    def test_impossible_and_zero_denominator(self):
        row = dict(x=(1,) * 49, y=(1,) * 49, den=4, unit=2, bad_adj=49, bad_ind=2401,
                   q_adj=Fraction(3, 4), q_ind=Fraction(3, 4))
        rows = tuple(dict(row, t=i + 60) for i in range(199))
        counts, _ = summarize("M", rows)
        self.assertEqual(counts["never_pass"], 199)
        self.assertEqual(counts["pct_independent"], "UNKNOWN")
        self.assertEqual(counts["depends"], 0)

    def test_invalid_inputs(self):
        for x, y, den in (((), (), 1), ((1,), (1, 2), 1), ((0,), (1,), 1),
                          ((1,), (-1,), 1), ((1,), (1,), 0), ((1.,), (1,), 1)):
            with self.assertRaises(ValueError):
                _extremes(x, y, den)
        with self.assertRaises(ValueError):
            summarize("H", (dict(fixture(True), t=60),) * 199)


if __name__ == "__main__":
    unittest.main()
