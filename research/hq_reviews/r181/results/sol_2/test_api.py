import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve()
sys.path[:0] = [str(HERE.parents[3]), str(HERE.parent)]

import api
from r181 import feed
from run import main


class TransitionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = feed.cases()

    def test_strict_boundary_and_no_reentry(self):
        row = self.rows[270]
        self.assertEqual(self.rows[269]["end"], "2019-06-28")
        self.assertEqual((row["day"], row["end"]), ("2019-06-28", "2019-07-31"))
        inherited = next(r for r in self.rows[271:] if not any(
            r["after"][b]["substitution"] for b in feed.BOOKS
        ))
        for g in feed.GROUPS:
            self.assertEqual(api.transition(row, g), {
                "strict_in": True, "strict_out": False,
                "first_dependent": True, "substitution": True,
            })
            self.assertEqual(api.transition(inherited, g), {
                "strict_in": False, "strict_out": False,
                "first_dependent": False, "substitution": False,
            })
        self.assertTrue(all(x["continuous_shares"] == "STOP" for x in row["after"].values()))
        inconsistent = {
            **inherited,
            "after": {**inherited["after"], "H": {**inherited["after"]["H"], "phase": "STRICT"}},
        }
        with self.assertRaises(ValueError):
            api.transition(inconsistent, "HBM")

    def test_dependency_only_in_equal_weight_control(self):
        complete = self.rows[269]
        after = complete["after"]
        row = {**complete, "after": {
            **after, "E": {**after["E"], "phase": "FLAT", "substitution": True},
        }}
        self.assertTrue(api.transition(row, "HBM")["strict_out"])
        self.assertFalse(api.transition(row, "HBM")["substitution"])
        self.assertTrue(api.transition(row, "HBME")["first_dependent"])

    def test_counts_and_rolling_windows_on_published_calendar(self):
        result = api.study()
        self.assertEqual(len(result["calendar"]), 300)
        self.assertEqual(result["groups"]["HBM"], result["groups"]["HBME"])
        self.assertEqual(result["nominal_slices"]["total"], {
            "slices": 548, "strict_in": 432, "flat_in": 116, "strict_out": 428, "flat_out": 120,
        })
        for scope_name, rows, expected in (
            ("full", self.rows, (300, 271, 270, 205)),
            ("nominal", [row for row in self.rows if row["nominal"]], (137, 108, 107, 107)),
        ):
            scope = result["groups"]["HBME"][scope_name]
            periods = scope["periods"]
            counts = tuple(
                periods[name]["count"] for name in ("all", "strict_in", "strict_out", "strict_active")
            )
            self.assertEqual(counts, expected)
            self.assertEqual(scope["denominator"], expected[0])
            self.assertEqual(scope["delete_only_error"], {
                "extra_dates": 25, "extra_full_years": [2020],
                "extra_windows": {"12": 2, "24": 0, "60": 0}, "extra_longest_months": 0,
            })
            strict = [all(r["after"][b]["phase"] == "STRICT" for b in feed.BOOKS) for r in rows]
            for n in (12, 24, 60):
                denominator = len(rows) - n + 1
                windows = sum(all(strict[i:i + n]) for i in range(denominator))
                self.assertEqual(periods["strict_out"]["windows"][str(n)], {
                    "count": windows, "denominator": denominator,
                })

    def test_missing_month_splits_window(self):
        rows = self.rows[:61]
        days = {row["day"] for row in rows}
        days.remove(rows[30]["day"])
        counts = api._window_counts(api._segments(rows, {row["day"] for row in rows}))
        r = api._profile(rows, days, counts)
        self.assertEqual(r["longest"], 30)
        self.assertEqual(r["start"], rows[0]["day"])
        self.assertEqual(r["windows"], {
            "12": {"count": 38, "denominator": 50},
            "24": {"count": 14, "denominator": 38},
            "60": {"count": 0, "denominator": 2},
        })
        self.assertEqual(
            r["segments"],
            api._segments(rows[:30] + rows[31:], days),
        )

    def test_signal_command_reads_only_signal_inputs(self):
        read = feed._records

        def at_signal(name):
            self.assertIn(name, (feed.ADMISSION, feed.SIGNALS))
            return read(name)

        with TemporaryDirectory() as work, patch.object(feed, "_records", at_signal):
            out = Path(work) / "signal"
            args = [str(HERE.parents[5]), str(out), "--signal", "HBM", "2019-06-28"]
            self.assertEqual(main(args), 0)
            result = json.loads((out / "summary.json").read_bytes())["result"]
        self.assertTrue(result["ready"])
        self.assertTrue(result["strict_in"])
        self.assertEqual(set(result), {"day", "ready", "reason", "strict_in", "books"})
        for book in result["books"].values():
            self.assertEqual(set(book), {"prior", "method", "positive"})
