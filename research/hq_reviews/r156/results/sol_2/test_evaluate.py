from fractions import Fraction as F
from math import log
import unittest

from api import EPS, YEAR, _above_log_cutoff, _windows, evaluate, feed
from run import COUNTERS, _phases, summarize


def position(t, z_i=F(1), z_r=F(1, 2)):
    return dict(t=t, z_i=z_i, z_r=z_r)


class EvaluationTest(unittest.TestCase):
    def test_exact_capital_comparison_and_annual_mean(self):
        rows = (position(60), position(61), position(62, F(0), F(0)))
        result = evaluate(rows, (F(1, 2), F(-1, 2), F(1, 2)))
        self.assertEqual(set(result), {*COUNTERS, "delta"})
        self.assertEqual({key: value for key, value in result.items() if key != "delta"}, dict(
            over_i=1, over_r=0, prevented=1, better=1, worse=1, equal=1, support=1,
        ))
        self.assertAlmostEqual(result["delta"], (log(3 / 2) + log(5 / 6)) / 3, places=14)

    def test_exact_limit_with_one_bit_beyond_it(self):
        l = feed.LIMIT
        tiny = F(1, 2 ** 300)
        rows = tuple(position(t, z_r=F(0)) for t in (60, 61, 62))
        result = evaluate(rows, (l - tiny, l, l + tiny))
        self.assertEqual((result["over_i"], result["over_r"], result["prevented"]), (1, 0, 1))
        self.assertEqual(result["better"], 3)

    def test_missing_outcome_and_reversed_order_are_rejected(self):
        rows = (position(60), position(61))
        for actual in ((F(1, 5),), (F(1, 5), None)):
            with self.assertRaises(ValueError):
                evaluate(rows, actual)
        with self.assertRaises(ValueError):
            evaluate(rows[::-1], (F(0), F(0)))

    def test_large_relative_change_with_zero_managed_share(self):
        result = evaluate((position(60, z_r=F(0)),), (F(-(2 ** 1100)),))
        self.assertEqual((result["worse"], result["over_i"], result["over_r"]), (1, 0, 0))
        self.assertAlmostEqual(result["delta"], -1100 * log(2), places=11)

    def test_exact_support_cutoff_and_calendar_packing(self):
        self.assertFalse(_above_log_cutoff(EPS + EPS ** 2 / 2))
        self.assertTrue(_above_log_cutoff(EPS + EPS ** 2))
        rows = tuple(position(t) for t in (60, 61, 71, 72, 83, 84))
        result = evaluate(rows, (F(1, 2),) * len(rows))
        self.assertEqual(result["support"], 3)

    def test_only_phase_directions_are_returned(self):
        rows = tuple(position(t) for t in (60, 61, 72, 73))
        windows = _windows(rows, (F(1, 2), F(-1, 2), F(1, 2), F(-1, 2)))
        self.assertEqual(_phases(windows), dict(positive=1, negative=1, zero=10))


class PublicationTest(unittest.TestCase):
    def test_publishes_only_h_mean_at_five_disjoint_windows(self):
        rows = tuple(position(60 + i, z_r=F(0)) for i in range(feed.ORIGINS))
        panel = {book: rows for book in feed.BOOKS}
        outcomes = {book: (F(1, 3),) * len(rows) for book in feed.BOOKS}
        for minimum in (4, 5):
            outcomes["H"] = tuple(F(1, 2) if i in range(0, minimum * YEAR, YEAR) else F(0)
                                  for i in range(len(rows)))
            report = summarize(panel, outcomes)
            self.assertEqual(set(report), {"status", "books", "delta_h_bp", "phases"})
            self.assertEqual(report["books"]["H"]["support"], minimum)
            for summary in report["books"].values():
                self.assertEqual(set(summary), set(COUNTERS))
                self.assertTrue(all(type(value) is int for value in summary.values()))
            if minimum == 4:
                self.assertIsNone(report["delta_h_bp"])
            else:
                self.assertEqual(report["delta_h_bp"], round(10_000 * 5 * log(2) / len(rows), 6))


if __name__ == "__main__":
    unittest.main()
