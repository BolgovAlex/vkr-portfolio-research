from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r178 import feed
from r178.results.sol_1.api import blocks


def make_series(ratios, half=None):
    periods = []
    start = "2000-12-31"
    capital = Q(1)
    factors = list(ratios) if half is None else [*ratios, half]
    for year, ratio in enumerate(factors, 2001):
        months = 6 if half is not None and year == 2001 + len(ratios) else 12
        end = f"{year}-06-30" if months == 6 else f"{year}-12-31"
        left = feed.Leg(
            "H", start, end, months, capital, capital * ratio,
            0, 0, 0, None, None, "STRICT",
        )
        right = feed.Leg(
            "M", start, end, months, Q(1), Q(1),
            0, 0, 0, None, None, "STRICT",
        )
        periods.append(feed.Period(left, right))
        start, capital = end, left.closing
    return tuple(periods)


class TestBlocks(unittest.TestCase):
    def test_published_h_minus_m_minimal_block(self):
        periods = feed.series("H-M", 270)
        answer = blocks(periods)
        self.assertEqual((answer["loss_k"], answer["reverse_k"]), (3, 3))
        chosen = answer["frontier"][3]
        self.assertEqual(chosen["years"], [2011, 2012, 2013])
        self.assertEqual(chosen["months"], 234)
        remaining = tuple(p for p in periods if p.year not in chosen["years"])
        self.assertEqual(chosen["ratio"], feed.exact(feed.total(remaining)))
        self.assertEqual(chosen["bp"], "-61.13967304")
        full_years = len(periods) - 1
        for size in (1, 2):
            for start in range(full_years - size + 1):
                self.assertGreater(feed.total(periods[:start] + periods[start + size :]), 1)

    def test_published_b_minus_e_single_years(self):
        for horizon, critical in ((270, [1998]), (264, []), (300, [1998, 1999])):
            with self.subTest(horizon=horizon):
                answer = blocks(feed.series("B-E", horizon))
                self.assertEqual(answer["single_loss"], critical)
                self.assertEqual(answer["single_reverse"], critical)

    def test_calendar_excludes_nonadjacent_years_and_keeps_half_year(self):
        series = make_series([Q(2), Q(1, 2), Q(2)], half=Q(3, 2))
        answer = blocks(series)
        self.assertLess(feed.total(series) / (series[0].ratio * series[2].ratio), 1)
        self.assertIsNone(answer["loss_k"])
        self.assertIsNone(answer["reverse_k"])
        self.assertEqual(answer["frontier"][2]["years"], [2001, 2002])
        self.assertEqual(answer["frontier"][2]["ratio"], (3, 1))
        self.assertEqual(answer["frontier"][3]["years"], [2001, 2002, 2003])
        self.assertEqual(answer["frontier"][3]["months"], 6)
        self.assertEqual(answer["frontier"][3]["ratio"], (3, 2))
        with self.assertRaises(ValueError):
            blocks((series[0], series[2]))

    def test_loss_before_strict_reversal_in_both_directions(self):
        for direction in (1, -1):
            with self.subTest(direction=direction):
                series = make_series([r**direction for r in (Q(2), Q(2), Q(1, 2))])
                answer = blocks(series)
                self.assertEqual(answer["sign"], direction)
                self.assertEqual((answer["loss_k"], answer["reverse_k"]), (1, 2))
                self.assertEqual(answer["single_loss"], [2001, 2002])
                self.assertEqual(answer["single_reverse"], [])
                self.assertEqual(answer["frontier"][1]["years"], [2001])
                self.assertEqual(answer["frontier"][1]["ratio"], (1, 1))
                self.assertEqual(
                    answer["frontier"][2]["ratio"], feed.exact(Q(1, 2)**direction)
                )
                self.assertEqual(answer["frontier"][-1]["months"], 12)

    def test_all_critical_single_years_and_exact_tiny_sign(self):
        for direction in (1, -1):
            series = make_series([r**direction for r in (Q(3), Q(10), Q(1, 5), Q(1, 2))])
            answer = blocks(series)
            self.assertEqual(answer["single_loss"], [2001, 2002])
            self.assertEqual(answer["single_reverse"], [2002])
        near = Q(10**45 + 1, 10**45)
        answer = blocks(make_series([near, Q(1)]))
        self.assertEqual(answer["frontier"][0]["bp"], "0.00000000")
        self.assertEqual(answer["sign"], 1)
        self.assertEqual(answer["single_loss"], [2001])
        even = blocks(make_series([near, 1 / near]))
        self.assertEqual(even["sign"], 0)
        self.assertEqual(len(even["frontier"]), 1)
        self.assertIsNone(even["loss_k"])
        self.assertIsNone(even["reverse_k"])
        self.assertEqual(even["single_loss"], [])
