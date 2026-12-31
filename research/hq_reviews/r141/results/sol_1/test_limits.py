from math import nextafter, prod
import unittest

from api import limits
from publication import visible_turnover
from run import verdict


def book(g, turnover=None):
    return dict(g=g, turnover=turnover if turnover is not None else (0.0,) * len(g),
                loss=tuple(1 - prod(g[i:i + 12]) for i in range(len(g) - 11)))


class LimitsTest(unittest.TestCase):
    def test_loss_exactly_at_limit_with_drawdown_above_limit(self):
        source = book((2.0, 0.375) + (1.0,) * 10, (0.2, 0.1) + (0.0,) * 10)
        self.assertEqual(source["loss"], (0.25,))
        actual = limits(source)
        self.assertEqual(actual["mdd"], 0.625)
        self.assertAlmostEqual(actual["turnover"], 0.3)
        self.assertEqual((actual["both"], actual["loss_only"], actual["drawdown_only"], actual["neither"]),
                         (0, 0, 1, 0))
        self.assertEqual(limits(book((0.75,) + (1.0,) * 11))["neither"], 1)

    def test_window_peak_starts_again_at_its_own_entry(self):
        result = limits(book((0.5,) + (1.0,) * 12))
        self.assertEqual(result["mdd"], 0.5)
        self.assertEqual((result["both"], result["loss_only"], result["drawdown_only"], result["neither"]),
                         (1, 0, 0, 1))

    def test_inconsistent_year_loss_stops_the_result(self):
        source = book((1.0,) * 12)
        source["loss"] = (0.3,)
        with self.assertRaises(ValueError):
            limits(source)

    def test_s01_allows_meeting_the_relative_threshold(self):
        for limit in (0.05, 0.25):
            self.assertEqual(verdict(limit, limit), "PASS")
            self.assertEqual(verdict(nextafter(limit, 1.0), limit), "BREACH")


class PublicationTest(unittest.TestCase):
    def test_four_changed_months_or_deviations_from_a_constant(self):
        base = tuple(i / 100 for i in range(1, 13))
        neighbor = tuple(x + 0.25 if i < 4 else x for i, x in enumerate(base))
        constant = (0.25,) * 8 + (0.0,) * 4
        allowed = visible_turnover(dict(M=base, H=neighbor, B=constant), (True,) * 12)
        self.assertEqual(allowed, {"M"})
