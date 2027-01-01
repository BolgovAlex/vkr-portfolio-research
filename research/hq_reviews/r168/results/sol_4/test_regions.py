from math import inf, nextafter
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r168 import feed
from api import _public_gains, _scores, regions


def active(month, h, b, y, fee):
    return {
        "day": f"1700-{month:02}-01",
        "ready": True,
        "books": {"M": {"samples": feed.laws(h, b), "y": y, "fee": fee}},
    }


class RegionTest(unittest.TestCase):
    def test_components_and_shared_shift(self):
        before = _scores((-0.02,), 0.01)
        after = _scores((-0.01,), 0.02)
        for actual, expected in zip(before, (0.03, 0.02, 0.01), strict=True):
            self.assertAlmostEqual(actual, expected)
        for actual, expected in zip(after, (0.03, 0.01, 0.02), strict=True):
            self.assertAlmostEqual(actual, expected)

    def test_main_numbers_keep_cash_month_in_calendar(self):
        rows = [active(i, (-0.02,), (0.02,), 0.01, 0.01) for i in range(1, 6)]
        rows.append({"day": "1700-06-01", "ready": False, "books": {"M": {"samples": None, "y": -0.08}}})
        result = regions(iter(rows))
        self.assertEqual([result[k] for k in ("calendar", "active", "events")], [6, 5, 0])
        self.assertEqual([result[k] for k in ("better", "tied", "worse")], [5, 0, 0])
        self.assertEqual(result["gains"], {"full": 200, "downside": 150, "upside": 50})
        self.assertEqual(result["changed_downside"], {"H": 5, "B": 0, "MIX": 5})

    def test_exact_alert_and_outcome_boundaries(self):
        h = (-0.05,) + (0,) * 9
        b = (nextafter(-0.05, inf),) + (0,) * 9
        rows = [active(1, h, b, -0.05, 0.01), active(2, h, b, nextafter(-0.05, inf), 0.01)]
        result = regions(rows)
        self.assertEqual(result["events"], 1)
        self.assertEqual(result["alerts"], {"H": 2, "B": 0, "MIX": 0})
        self.assertEqual([result[k] for k in ("better", "tied", "worse")], [0, 2, 0])

    def test_sparse_recoverable_difference_suppresses_both_parts(self):
        deltas = [(0.002, 0.001, 0.001)] * 4 + [(0.003, 0.002, 0.001)]
        self.assertEqual(_public_gains(deltas), {"full": 22, "downside": None, "upside": None})

    def test_sparse_full_cannot_be_recovered_from_parts(self):
        deltas = [(0, 0.001, -0.001)] * 4 + [(0.001, 0.002, -0.001)]
        self.assertEqual(_public_gains(deltas), {"full": None, "downside": None, "upside": None})

    def test_a_repeated_calendar_month_is_not_a_new_contributor(self):
        row = active(1, (-0.02,), (0.02,), 0.01, 0.01)
        with self.assertRaises(ValueError):
            regions([row, dict(row, day="1700-01-31")])


if __name__ == "__main__":
    unittest.main()
