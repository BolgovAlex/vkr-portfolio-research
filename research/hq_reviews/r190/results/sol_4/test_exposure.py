"""Авторские проверки покрытия, границ окна и общих дат"""

from calendar import monthrange
from copy import deepcopy
from datetime import date
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r190 import feed
from r190.results.sol_4.api import exposure, study


def calendar(events):
    rows = []
    day = date(1996, 12, 31)
    for step in range(1, 301):
        year, offset = divmod(12 * 1996 + 11 + step, 12)
        month = offset + 1
        end = date(year, month, monthrange(year, month)[1])
        rows.append({
            "step": step, "day": day.isoformat(), "end": end.isoformat(),
            **{book: book == "H" and step in events for book in feed.BOOKS},
        })
        day = end
    return rows


class ExposureTests(unittest.TestCase):
    def test_substitution_at_start_is_prior_and_at_end_is_direct(self):
        months = calendar({12, 13, 300})
        snapshot = deepcopy(months)
        answer = exposure(months, "H")
        windows = answer["windows"]
        self.assertEqual(len(windows), 289)
        for i, steps, prior in (
            (0, [12], False),
            (1, [12, 13], False),
            (12, [13], True),
            (13, [], True),
            (287, [], True),
            (288, [300], True),
        ):
            self.assertEqual(windows[i], {"window": i, "direct_steps": steps, "prior": prior})
        self.assertEqual(answer["hits"], 25)
        self.assertEqual(answer["dates"], [months[step - 1]["end"] for step in (12, 13, 300)])
        self.assertEqual(months, snapshot)

    def test_final_step_has_only_one_direct_window(self):
        result = exposure(calendar({300}), "H")
        self.assertEqual((result["direct"], result["inherited_only"], result["strict"], result["hits"]),
                         (1, 0, 288, 1))
        self.assertEqual(result["windows"][-1], {"window": 288, "direct_steps": [300], "prior": False})

    def test_no_substitutions_remains_strict(self):
        result = exposure(calendar({12}), "B")
        self.assertEqual((result["direct"], result["inherited_only"], result["strict"], result["hits"]),
                         (0, 0, 289, 0))
        self.assertEqual(result["dates"], [])

    def test_bad_calendar_or_flag_stops(self):
        for bad in ({"day": "1997-11-29"}, {"H": 1}):
            months = calendar({12})
            months[11].update(bad)
            with self.assertRaisesRegex(ValueError, "^STOP$"):
                exposure(months, "H")

    def test_report_for_measured_calendar(self):
        result = study()
        all_books = {**result["books"], "UNION": result["union"]}
        for book, direct, inherited, hits in (
            ("H", 28, 2, 44), ("B", 28, 2, 50), ("M", 24, 6, 32),
            ("E", 28, 2, 50), ("UNION", 28, 2, 50),
        ):
            with self.subTest(book=book):
                report = all_books[book]
                self.assertEqual((report["direct"], report["inherited_only"], report["strict"], report["hits"]),
                                 (direct, inherited, 259, hits))
                distribution = report["direct_count_distribution"]
                self.assertEqual(distribution["0"], 259 + inherited)
                self.assertEqual(sum(int(k) * n for k, n in distribution.items()), hits)
                year, = report["inherited_only_calendar_years"]
                self.assertEqual((year["window"], year["start"], year["end"]),
                                 (276, "2019-12-31", "2020-12-31"))
        self.assertEqual([x["windows"] for x in result["date_events"]], [12, 12, 12, 8, 6])
        self.assertEqual(len(result["union"]["dates"]), 5)
        self.assertEqual(result["dates_common_to_all"], ["2019-07-31", "2021-01-29", "2021-05-28"])
        self.assertEqual(sum(r["windows"] for r in result["date_events"]), result["union"]["hits"])


if __name__ == "__main__":
    unittest.main()
