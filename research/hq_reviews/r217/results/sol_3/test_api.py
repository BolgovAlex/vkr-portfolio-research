from unittest import TestCase
from unittest.mock import patch

from api import _count_pair, _pair_counts, _tally, costs, feed, study


def annual(values):
    width = feed.WIDTH
    return tuple(sum(values[start:start + width]) for start in range(len(values) - width + 1))


class CostsTests(TestCase):
    def test_calendar_counts_for_fees_and_cash_rule(self):
        months = 2 * feed.WIDTH + 1
        net, drag, ready = [0] * months, [0] * months, [1] * months
        target = 2 * feed.DELTA
        for month, value in ((0, -1000), (12, target - 900), (13, 1300 - target), (24, target - 900)):
            net[month] = value
        drag[0], drag[12], drag[13] = 200, 600, 400
        ready[0] = 0

        zeros = annual([0] * months)
        books = dict.fromkeys(feed.BOOKS, (zeros, zeros))
        books["B"] = (annual(net), annual(drag))
        complete = tuple(value == feed.WIDTH for value in annual(ready))
        report = _tally(books, complete, feed.selections(months, feed.WIDTH))
        self.assertEqual(report["n"], 3)
        self.assertEqual(report["full_ready_counts"], {"1": 2, "2": 1})
        bm = report["pairs"]["B-M"]

        # Два отрицательных итога и один положительный
        self.assertEqual(bm["net"], {"negative": 2, "zero": 0, "positive": 1})
        self.assertEqual(bm["gross"], {"negative": 0, "zero": 1, "positive": 2})
        self.assertEqual(bm["drag"], {"negative": 0, "zero": 0, "positive": 3})
        self.assertEqual(bm["full_ready"], {"negative": 0, "zero": 0, "positive": 3})
        self.assertEqual(bm["cash_rule"], {"negative": 2, "zero": 1, "positive": 0})
        self.assertEqual(bm["full_ready_opposite"], 2)
        self.assertEqual((bm["strict_flips"], bm["near_zero_transitions"]), (1, 1))
        self.assertEqual((bm["threshold_flips"], bm["near_threshold_transitions"]), (1, 0))

    def test_threshold_edge_and_exact_equality(self):
        counts = _pair_counts()
        years = feed.SIZE
        tolerance = years * feed.TOL
        target = years * feed.DELTA
        below = target - tolerance - 1
        _count_pair(counts, (below, tolerance + 1, 0), (0, 0, 0), years)
        _count_pair(counts, (below, 2 * tolerance + 1, 0), (0, 0, 0), years)
        _count_pair(counts, (target + tolerance + 1, 0, 0), (0, 2 * tolerance + 2, 0), years)
        self.assertEqual(counts["threshold_flips"], 1)
        self.assertEqual(counts["near_threshold_transitions"], 2)
        self.assertEqual(counts["gross_threshold_equal"], 1)
        self.assertEqual(counts["net_threshold_equal"], 0)
        self.assertEqual(counts["strict_flips"], 0)

    def test_missing_data_are_unknown_and_bad_width_stops(self):
        with patch.object(feed, "cases", return_value=[{}]):
            report = study()
        self.assertEqual(set(report), {"cases", "summary", "panel"})
        self.assertEqual(set(report["cases"]), {"STRICT"})
        result = report["cases"]["STRICT"]
        self.assertEqual((result["status"], result["n"]), ("UNKNOWN", 0))
        self.assertIn("UNKNOWN", report["panel"]["answer"])
        with self.assertRaisesRegex(ValueError, "^STOP"):
            costs({"ready": [12]})
