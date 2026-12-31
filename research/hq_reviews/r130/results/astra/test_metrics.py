"""Арифметика концентрации и правых краев без финансовых наблюдений"""

import sys
import unittest
from fractions import Fraction as Q
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r130 import feed
from r130.results.astra import metrics, run


class Mass(unittest.TestCase):
    def test_direct_weights_on_uneven_months(self):
        counts = [0, 60, 59, 120, 60, 83]
        sample = [60, 120, 60, 83]
        weights = [Q(1, len(sample) * n) for n in sample for _ in range(n)]
        square = sum(w*w for w in weights)
        a = metrics.mass(counts)
        self.assertEqual(sum(weights), 1)
        self.assertEqual(a["rows"], len(weights))
        self.assertEqual(a["inverse_hhi"], 1/square)
        self.assertLess(a["retained"], 1)
        self.assertEqual(a["ties"], 2)
        self.assertEqual(a["square_share"], sum(w*w for w in weights[:60])/square)
        self.assertEqual(a["month_share"], sum(weights[:60]))
        self.assertEqual(a["uniform_share"], Q(60, len(weights)))

    def test_identical_sizes(self):
        a = metrics.mass([60]*60)
        self.assertEqual(a["inverse_hhi"], 3600)
        self.assertEqual(a["retained"], 1)
        self.assertEqual(a["square_share"], Q(1, 60))
        self.assertEqual(a["ties"], 60)

    def test_empty_and_no_passing_month(self):
        a = metrics.mass([59]*30 + [0]*30)
        self.assertEqual(a["months"], 0)
        self.assertIsNone(a["inverse_hhi"])
        self.assertEqual(metrics.display(a)["retained"], "UNKNOWN")
        self.assertEqual(metrics.mass([0, 60, 1])["inverse_hhi"], 60)

    def test_bound_and_first_tie(self):
        counts = [60, 80, 60]
        a = metrics.mass_row("s", "e", "BASE", counts, [{"day": k} for k in "xyz"])
        self.assertEqual((a["narrow_end"], a["ties"]), ("x", 2))
        self.assertLessEqual(a["ess"], a["rows"])


class Calendar(unittest.TestCase):
    def test_first_complete_year_and_edge(self):
        ends = feed.CALENDAR[1:]
        self.assertEqual((ends[0], ends[-1]), ("1997-01-31", "2021-12-31"))
        all_months = metrics.coverage(ends, [True]*300)
        self.assertEqual((all_months["years"], all_months["longest"]), (25, 300))
        self.assertEqual(all_months["first_gap"], "NONE")
        mask = [False] + [True]*11 + [True]*12 + [False]*276
        r = metrics.coverage(ends, mask)
        self.assertEqual((r["years"], r["full_years"]), (1, "1998"))
        self.assertEqual((r["first_ok"], r["gap_after_ok"]), (ends[1], ends[24]))
        self.assertEqual(r["longest"], 23)

    def test_break_in_middle_and_earliest_tie(self):
        ends = feed.CALENDAR[1:6]
        r = metrics.coverage(ends, [True, True, False, True, True])
        self.assertEqual((r["runs"], r["longest"], r["finish"]), (2, 2, ends[1]))
        self.assertEqual(metrics.coverage(ends, [False]*5)["first_ok"], "NONE")
        with self.assertRaises(ValueError):
            metrics.coverage([ends[1], ends[1]], [True, False])

    def test_history_and_current_not_interchangeable(self):
        ends = feed.CALENDAR[1:4]
        windows = {(day, "BASE"): {"good": n} for day, n in zip(ends, [60, 59, 36])}
        current = {day: dict(v16=k, outside_b=0, b=9, full=k) for day, k in zip(ends, [7, 9, 8])}
        current[ends[2]]["outside_b"] = 1
        stats = metrics.periods(ends, windows, current, ["BASE"])
        tally = {(r["threshold"], r["min_current"]):r["passed"]
                 for r in stats if r["sample"] == "BASE"}
        self.assertEqual((tally[36, 0], tally[36, 8]), (3, 1))
        self.assertEqual((tally[60, 0], tally[60, 8]), (1, 0))

    def test_missing_block_does_not_remove_later_signals(self):
        def fake_windows(root, *, first=feed.FIRST):
            for day in feed.DAYS[feed.DAYS.index(first):]:
                if day == feed.DAYS[1]:
                    raise ValueError("Отсутствует блок")
                yield dict(day=day), ()
        with patch.object(feed, "windows", fake_windows):
            rows = list(run.inputs(None))
        self.assertEqual([x[0] for x in rows], list(feed.DAYS))
        self.assertEqual([x[0] for x in rows if x[1] is None], [feed.DAYS[1]])
        self.assertEqual(rows[-1], (feed.LAST, {"day": feed.LAST}, ()))
