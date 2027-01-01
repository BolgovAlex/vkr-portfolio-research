"""Авторские проверки без локальной рыночной панели"""

from itertools import combinations
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r162 import feed
from api import MODES, Stop, _counts, capacity, funding
from run import public_means


def point(due, sale=0):
    return dict(payment=due, proceeds=sale)


def artificial(rows):
    for changes, pair_z in rows:
        books = {}
        for book in feed.BOOKS:
            base, stress = changes.get(book, (0.06, 0.06))
            z = {"H": pair_z[0], "M": pair_z[1]}.get(book, 0)
            points = {}
            for f, bp in MODES:
                points[(f, 0)] = dict(point(base, 0.05), z=0)
                points[(f, bp)] = dict(point(stress, 0.05), z=z)
            books[book] = dict(cash=0.07, points=points)
        yield dict(books=books)


class FundingTests(unittest.TestCase):
    def test_zero_receipt_exact_contact_and_full_shortfall(self):
        self.assertEqual(capacity(0.125, point(0.125)).minimum_pct, 0)
        self.assertEqual(capacity(0.125, point(0.125 + feed.EPS / 2)).deficit(0), 0)
        with self.assertRaisesRegex(Stop, "полном зачете"):
            capacity(0.125, point(0.25))
        self.assertEqual(capacity(0.125, point(0.25, 0.25)).deficit(50), 0)
        self.assertGreater(capacity(0.125, point(0.25, 0.25)).deficit(25), 0)
        self.assertEqual(capacity(0.125, point(0.25, 0.125)).deficit(100), 0)
        with self.assertRaises(Stop):
            capacity(0.125, point(0.25, 0.10))

    def test_maximum_matches_enumeration_with_rescued_month(self):
        base, stress = (0, 1, 0, 0), (1, 0, 1, 0)
        for k in range(5):
            expected = max(
                sum(stress[i] if i in dates else base[i] for i in range(len(base)))
                for size in range(k + 1) for dates in combinations(range(len(base)), size)
            )
            self.assertEqual(_counts(base, stress, {1}, k)["worst"], expected)
        self.assertEqual(_counts(base, stress, {1}, 2)["low"], 0)

    def test_common_hm_dates_and_any_is_formed_before_maximum(self):
        rows = tuple(artificial((
            ({"H": (0.06, 0.08), "M": (0.08, 0.08)}, (-0.004, -0.001)),
            ({"M": (0.06, 0.08)}, (-0.0002, -0.002)),
            ({"B": (0.08, 0.06)}, (0, 0)),
            ({"H": (0.06, 0.08), "M": (0.06, 0.08)}, (-0.001, -0.001)),
        )))
        with patch.object(feed, "K", 1):
            result = funding(rows)
        for books in result.values():
            self.assertEqual(books["H"]["0"], dict(base=0, low=1, worst=1))
            self.assertEqual(books["M"]["0"], dict(base=1, low=1, worst=2))
            self.assertEqual(books["ANY"]["0"], dict(base=2, low=2, worst=3))
            self.assertEqual(books["ANY"]["25"], dict(base=0, low=0, worst=0))
            self.assertEqual(books["ANY"]["100"], dict(base=0, low=0, worst=0))

    def test_hides_reconstructible_rare_difference(self):
        x = tuple(0.08 + 0.001 * i for i in range(20))
        y = tuple(v + (0.02 if i < 4 else 0) for i, v in enumerate(x))
        one, two = ("3/10", "H", "0", "base"), ("3/10", "H", "0", "low")
        old = [(0.01,) * len(x)]
        self.assertIsNotNone(public_means({two: y}, old)[two])
        released = public_means({one: x, two: y}, old)
        self.assertIsNotNone(released[one])
        self.assertIsNone(released[two])
        self.assertIsNone(public_means({two: y}, [x])[two])

    def test_structural_zero_and_supported_contrast(self):
        x = tuple(0.1 if i < 5 else 0.2 for i in range(20))
        y = tuple(0.3 if i < 10 else 0.1 for i in range(20))
        a, b = ("3/10", "H", "0", "base"), ("3/10", "M", "0", "base")
        full = ("3/10", "H", "100", "low")
        means = public_means({a: x, b: y, full: (0.0,) * 20}, [(0.01,) * 20])
        self.assertAlmostEqual(means[a], 0.175)
        self.assertAlmostEqual(means[b], 0.2)
        self.assertEqual(means[full], 0)
