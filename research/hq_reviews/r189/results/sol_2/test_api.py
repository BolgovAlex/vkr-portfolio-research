from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve()
sys.path[:0] = [str(HERE.parents[3]), str(HERE.parent)]

import api
from r189 import feed


def _segment(values):
    start = date(2020, 1, 1)
    return [
        {
            "book": "H", "point": 0 if i == 0 else None,
            "date": (start + timedelta(days=i)).isoformat(),
            "nav_usd": Decimal(nav), "cash_usd": Decimal(nav), "equity_usd": Decimal(0),
            "pending_usd": Decimal(0), "rights_usd": Decimal(0),
        }
        for i, nav in enumerate(values)
    ]


class PathTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = api.study()

    def test_exact_ten_percent_and_first_tied_indices(self):
        segment = _segment([100, 120, 120, 108, 108, 119, 120])
        before = deepcopy(segment)
        with patch.object(feed, "paths", side_effect=AssertionError("чтение за границей окна")):
            r = api.path(segment)
        self.assertEqual(segment, before)
        self.assertEqual((r["peak"], r["trough"], r["recovery"]), ("2020-01-02", "2020-01-04", "2020-01-07"))
        self.assertEqual(r["timing"]["peak_to_recovery"], {"days": 5, "steps": 5})
        self.assertEqual(r["loss_pct"], "-20.000000000000")
        self.assertEqual(r["from_start_pct"], "0.000000000000")
        self.assertEqual(r["drawdown_pct"], "10.000000000000")
        self.assertTrue(r["gain_with_drop"])

    def test_right_censor_and_first_absolute_minimum(self):
        segment = _segment([120, 120, 108, 108, 115, 120])
        before = api.path(segment[:-1])
        after = api.path(segment)
        self.assertEqual((before["minimum"], before["trough"]), ("2020-01-03", "2020-01-03"))
        self.assertEqual(before["min_nav_usd"], "108.00000000")
        self.assertEqual(before["recovery_status"], "UNKNOWN")
        self.assertIsNone(before["recovery"])
        self.assertIsNone(before["timing"]["trough_to_recovery"])
        self.assertEqual(before["timing"]["trough_to_window_end"], {"days": 2, "steps": 2})
        self.assertEqual(after["recovery"], "2020-01-06")

    def test_no_drawdown_returns_start_three_times(self):
        r = api.path(_segment([100, 100, 101]))
        self.assertEqual((r["peak"], r["trough"], r["recovery"]), ("2020-01-01",) * 3)
        self.assertEqual(r["drawdown_pct"], "0.000000000000")
        self.assertEqual(r["recovery_status"], "NO_DRAWDOWN")
        self.assertFalse(r["gain_with_drop"])

    def test_stops_on_bad_calendar_and_balance(self):
        segment = _segment([100, 90, 95])
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.path([segment[0], segment[2], segment[1]])
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.path(segment[:2] + [{**segment[2], "cash_usd": Decimal(94)}])
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.path(_segment([0, 1]))

    def test_all_windows_and_deepest_gain_on_real_paths(self):
        r = self.report
        self.assertEqual(sum(len(b["windows"]) for b in r["books"].values()), 52)
        self.assertEqual(r["overall"]["gains"], 48)
        self.assertEqual(r["overall"]["gain_with_drop_of_all"]["count"], 8)
        self.assertEqual(r["overall"]["gain_with_drop_of_gains"]["denominator"], 48)
        self.assertEqual(r["boundary_pair"]["gain_with_drop_of_gains"]["count"], 2)
        self.assertEqual(r["gain_with_drop_distinct_date_pairs"], 2)
        self.assertEqual(r["gain_with_drop_distinct_book_episodes"], 4)
        deepest = r["deepest_gain"]["case"]
        self.assertEqual((deepest["book"], deepest["window"], deepest["drawdown_pct"]),
                         ("M1", 10, "15.453074037835"))
        self.assertEqual(deepest["end_nav_usd"], "114558.23278000")
        self.assertIsNone(deepest["recovery"])

    def test_later_window_can_observe_recovery_of_same_episode(self):
        m3 = self.report["books"]["M3"]
        repeated = next(e for e in m3["repeated_episodes"] if e["trough"] == "2018-12-24")
        self.assertEqual(repeated["windows"], [9, 10, 11, 12])
        self.assertEqual(repeated["recovered_windows"], [12])
        self.assertIsNone(m3["windows"][11]["recovery"])
        self.assertEqual(m3["windows"][12]["recovery"], "2019-03-21")
