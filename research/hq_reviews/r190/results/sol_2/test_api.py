import sys
import unittest
from calendar import monthrange
from copy import deepcopy
from datetime import date
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from api import _activity, _risk_bounds, calendar
from r190 import feed


def example():
    months = []
    start = "1996-12-31"
    for step in range(1, 301):
        year, month = divmod(step - 1, 12)
        year += 1997
        month += 1
        end = date(year, month, monthrange(year, month)[1]).isoformat()
        if step == 13:
            end = "1998-01-30"
        if step == 270:
            end = "2019-06-28"
        months.append({
            "step": step,
            "day": start,
            "end": end,
            "ready": not 37 <= step <= 101,
            "strict": step <= 270,
        })
        start = end
    phases = [
        {"phase": phase, "book": book, "windows": 22 if phase <= 6 else 21,
         "above_25": int(phase == 2 and book == "E")}
        for phase in range(12)
        for book in feed.BOOKS
    ]
    return months, phases


class CalendarTests(unittest.TestCase):
    def test_calendar_boundaries(self):
        months, phases = example()
        before = deepcopy((months, phases))
        result = calendar(months, phases)
        windows = result["windows"]
        self.assertEqual(len(windows), 289)
        self.assertEqual((result["strict_windows"], result["dependent_windows"]), (259, 30))
        self.assertEqual(result["boundary_counts"], {
            "strict_start_dependent_end": 12,
            "dependent_start_and_end": 18,
        })
        self.assertEqual(windows[258]["end"], "2019-06-28")
        self.assertEqual(windows[270]["start"], "2019-06-28")
        self.assertTrue(windows[270]["strict_start"])
        self.assertFalse(windows[270]["strict"])
        self.assertFalse(windows[271]["strict_start"])
        self.assertEqual((months, phases), before)

    def test_phases_keep_dates_and_share_only_boundaries(self):
        result = calendar(*example())
        windows = result["windows"]
        phase_zero, january = result["phase_calendar"][:2]
        self.assertEqual((phase_zero["total"], phase_zero["known"]), (25, 22))
        self.assertEqual((january["total"], january["known"]), (24, 22))
        self.assertEqual(
            (windows[1]["start"], windows[1]["end"]), ("1997-01-31", "1998-01-30")
        )
        for phase in range(12):
            chain = windows[phase::12]
            for left, right in zip(chain, chain[1:]):
                self.assertEqual(left["end"], right["start"])
                self.assertEqual(right["window"] - left["window"], 12)

    def test_exceedance_uses_exact_rank_and_phase_denominator(self):
        result = calendar(*example())
        phases = {(row["phase"], row["book"]): row for row in result["phases"]}
        edge = phases[2, "E"]
        self.assertEqual(
            (edge["known"], edge["total"], edge["above_25"], edge["max_allowed"]),
            (22, 24, 1, 1),
        )
        self.assertEqual((edge["new_to_breach"], edge["safe_to_pass"]), (1, 2))
        self.assertEqual(edge["var_status"], "UNKNOWN")
        self.assertEqual((_risk_bounds(25, 25, 1)["var_status"],
                          _risk_bounds(25, 25, 2)["var_status"]), ("PASS", "BREACH"))
        self.assertEqual((_risk_bounds(259, 289, 0)["new_to_breach"],
                          _risk_bounds(259, 289, 1)["safe_to_pass"]), (15, 17))

    def test_cash_only_windows_require_twelve_months_without_admission(self):
        result = calendar(*example())
        windows = result["windows"]
        counts = _activity(windows)
        self.assertEqual(counts["cash_only_windows"], 54)
        self.assertEqual((windows[35]["ready_steps"], windows[36]["ready_steps"]), (1, 0))
        self.assertEqual(_activity([])["cash_only_pct"], None)

    def test_rejects_moved_boundary_strict_reentry_and_phase_mismatch(self):
        months, phases = example()
        changes = (
            (months, 1, {"day": "1997-02-01"}),
            (months, 275, {"strict": True}),
            (phases, 0, {"windows": 21}),
        )
        for rows, index, changed in changes:
            with self.subTest(changed=changed):
                original = rows[index]
                rows[index] = {**original, **changed}
                with self.assertRaisesRegex(ValueError, "^STOP$"):
                    calendar(months, phases)
                rows[index] = original


if __name__ == "__main__":
    unittest.main()
