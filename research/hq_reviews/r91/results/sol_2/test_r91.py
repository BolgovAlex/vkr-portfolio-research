"""Авторские проверки глубины и дат, стыков и формата экрана"""

import csv
from datetime import date
from fractions import Fraction
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from drawdown import Point, join_orders, merge, recovery, summarize
from run import AUTHOR_TESTS, exact_decimal, run, summarize_output
from study import (
    DAILY_COLUMNS, MODELS, SCREEN_COLUMNS, VARIANTS, WINDOW_ORDER, YEARS, Refusal, calculate,
    load_segments, load_sessions, make_window, segment_slices, window_fields,
)


ROOT = Path(__file__).resolve().parents[5]


def points(*values):
    return [Point(date(2000, 1, index), Fraction(nav)) for index, nav in enumerate(values, 1)]


class TestDrawdown(unittest.TestCase):
    def test_equal_high_keeps_latest_and_equal_depth_keeps_earliest_trough(self):
        path = points(100, 110, 110, 99, 110, 99, 111)
        result = summarize(path)
        self.assertEqual(result.loss, Fraction(1, 10))
        self.assertEqual(result.worst.peak, path[2])
        self.assertEqual(result.worst.trough, path[3])
        self.assertEqual(recovery(result.worst, path), path[4].day)

    def test_monotonic_window_keeps_zero_with_empty_dates(self):
        path = points(100, 100, 110, 111)
        result = make_window(path)
        self.assertEqual(result.summary.loss, 0)
        self.assertIsNone(result.summary.worst)
        row = window_fields("2000", "H", "YEAR", result)
        self.assertTrue(all(row[field] is None for field in ("peak_date", "trough_date", "recovery_date")))
        self.assertEqual(result.recovery_status, "NO_DRAWDOWN")

    def test_cross_seam_depth_and_recovery(self):
        path = points(100, 120, 110, 96, 120, 121)
        parts = [summarize(path[:3]), summarize(path[2:4]), summarize(path[3:])]
        direct = summarize(path)
        self.assertEqual(direct.loss, Fraction(1, 5))
        self.assertGreater(direct.loss, max(part.loss for part in parts))
        self.assertEqual(direct.worst.peak, path[1])
        self.assertEqual(direct.worst.trough, path[3])
        self.assertEqual(recovery(direct.worst, path), path[4].day)
        self.assertEqual(join_orders(parts), dict.fromkeys(("LEFT", "RIGHT", "BALANCED"), direct))

    def test_seam_duplicate_peak_and_tied_cross_trough(self):
        path = points(120, 120, 108, 108, 119)
        left = summarize(path[:2])
        right = summarize(path[1:])
        result = merge(left, right)
        self.assertEqual(result.high, path[1])
        self.assertEqual(result.low, path[2])
        self.assertEqual(result.worst.peak, path[1])
        self.assertEqual(result.worst.trough, path[2])
        self.assertIsNone(recovery(result.worst, path))

    def test_no_recovery_through_last_close(self):
        path = points(100, 110, 92, 109, 110)
        cut = make_window(path[:-1])
        full = make_window(path)
        self.assertEqual(cut.summary.worst, full.summary.worst)
        self.assertIsNone(cut.recovered)
        self.assertEqual(cut.recovery_status, "UNKNOWN")
        self.assertEqual(full.recovered, path[-1].day)
        self.assertEqual(full.recovery_status, "OK")

    def test_seam_conflicts_fail(self):
        path = points(100, 110, 90)
        left = summarize(path[:2])
        for series in (path[2:], [Point(path[1].day, Fraction(111)), path[2]]):
            with self.subTest(series=series), self.assertRaisesRegex(ValueError, "граничное"):
                merge(left, summarize(series))

    def test_missing_and_invalid_sessions(self):
        repeated = points(100, 110)
        for series in ([], points(100, 0), repeated[::-1], repeated + repeated[-1:]):
            with self.subTest(series=series), self.assertRaises(ValueError):
                summarize(series)
        with self.assertRaises(ValueError):
            join_orders([])

    def test_exhaustive_synthetic_witnesses_against_direct_pair_order(self):
        for values in product((8, 9, 10), repeat=5):
            path = points(*values)
            candidates = [((peak.nav - low.nav) / peak.nav, low.day, peak.day)
                          for i, peak in enumerate(path) for low in path[i + 1:] if low.nav < peak.nav]
            direct = summarize(path)
            if candidates:
                loss, trough, peak = sorted(candidates,
                                            key=lambda item: (-item[0], item[1], -item[2].toordinal()))[0]
                self.assertEqual((direct.loss, direct.worst.trough.day, direct.worst.peak.day),
                                 (loss, trough, peak))
            else:
                self.assertIsNone(direct.worst)
            summaries = [summarize(path[0:2]), summarize(path[1:4]), summarize(path[3:])]
            self.assertTrue(all(combined == direct for combined in join_orders(summaries).values()), values)


class TestStudy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = calculate(ROOT)
        cls.report = summarize_output(cls.data)
        cls.screen = {(r["year"], r["window"], r["model"]): r for r in cls.data["screen"]}

    def test_screen_grid_and_distinct_daily_keys(self):
        expected = [(year, window, model) for year in YEARS for window in WINDOW_ORDER for model in MODELS]
        self.assertEqual(list(self.screen), expected)
        self.assertEqual(len(self.data["screen"]), 135)
        keys = [(r["year"], r["date"], MODELS.index(r["model"])) for r in self.data["daily"]]
        self.assertEqual(len(keys), 2280)
        self.assertEqual(keys, sorted(set(keys)))
        self.assertEqual(self.report["merged_checks"], 54)
        self.assertTrue(all(row["status"] == "OK" for row in self.data["joins"]))

    def test_capital_baselines_and_current_peak_reset(self):
        capital = {(row["year"], row["date"], row["model"]): row for row in self.data["capital"]}
        for year in YEARS:
            for model in MODELS:
                with self.subTest(year=year, model=model):
                    year_start = self.screen[year, "YEAR", model]["start"]
                    core = self.screen[year, "CORE", model]
                    initial = capital[year, year_start, model]
                    rebased = capital[year, core["start"], model]
                    self.assertEqual(initial["year_change_pct"], 0)
                    self.assertIsNone(initial["core_change_pct"])
                    self.assertEqual(initial["core_status"], "OUTSIDE_CORE")
                    self.assertEqual(rebased["core_change_pct"], 0)
                    self.assertEqual(rebased["core_drawdown_pct"], 0)
                    self.assertEqual(rebased["core_running_peak_usd"], core["start_usd"])
                    self.assertEqual(rebased["year_running_peak_usd"], 100000)

    def test_shared_calendar_date_keeps_two_distinct_starts(self):
        when = date(2019, 12, 31)
        rows = [r for r in self.data["daily"] if r["date"] == when and r["model"] == "H"]
        self.assertEqual([(r["year"], r["nav_usd"]) for r in rows],
                         [("2019", Fraction("119347.619602")), ("2020", Fraction(100000))])

    def test_edges_preserve_depth_and_rank_but_extend_recovery(self):
        for row in self.data["boundary"]:
            with self.subTest(year=row["year"], model=row["model"]):
                self.assertEqual(len({row[f"{name.lower()}_drawdown_pct"] for name in VARIANTS}), 1)
                self.assertEqual(row["year_rank"], row["core_rank"])
        self.assertEqual(self.report["year_order_changes"], 0)
        self.assertEqual(self.report["recovery_counts"]["CORE"], {"OK": 4, "UNKNOWN": 5})
        self.assertEqual(self.report["recovery_counts"]["YEAR"], {"OK": 7, "UNKNOWN": 2})
        self.assertEqual({(r["year"], r["model"], r["recovery_date"])
                          for r in self.report["additional_year_recoveries"]},
                         {("2019", "H", "2019-12-20"), ("2021", "B", "2021-12-15"),
                          ("2021", "M", "2021-12-09")})

    def test_understatement_on_real_2020_markowitz_window(self):
        row = self.report["worst_underestimate"]["YEAR"]
        self.assertEqual((row["year"], row["model"], row["peak_date"], row["trough_date"], row["recovery_date"]),
                         ("2020", "M", "2020-01-28", "2020-03-23", "2020-04-14"))
        peak = Fraction("103652.890785")
        bottom = Fraction("92256.350141")
        local_peak = Fraction("100574.580141")
        expected = 100 * (peak - bottom) / peak
        only_local = 100 * (local_peak - bottom) / local_peak
        self.assertEqual(row["max_drawdown_pct"], format(expected, ".12f"))
        self.assertEqual(row["max_local_drawdown_pct"], format(only_local, ".12f"))
        self.assertEqual(row["underestimate_pp"], format(expected - only_local, ".12f"))
        self.assertEqual(self.report["naive_underestimates"]["YEAR"], 7)

    def test_missing_archived_close_cannot_move_window(self):
        key = ("2020", "H")
        history = load_sessions(ROOT)[key]
        windows = load_segments(ROOT)[key]
        skipped = history[:4] + history[5:]
        with self.assertRaises(Refusal) as failure:
            segment_slices(skipped, windows, "/".join(key))
        self.assertEqual(failure.exception.status, "STOP")
        self.assertEqual(failure.exception.key, "2020/H/1")

    def test_exact_published_schemas_and_statuses(self):
        self.assertEqual(exact_decimal(Fraction(12345, 80)), "154.3125")
        with TemporaryDirectory() as work:
            folder = Path(work) / "output"
            run(ROOT, folder)
            for name, count, columns in (("screen", 135, SCREEN_COLUMNS), ("daily", 2280, DAILY_COLUMNS)):
                with self.subTest(name=name):
                    file = folder / f"{name}.csv"
                    content = file.read_bytes()
                    self.assertNotIn(b"\r", content)
                    self.assertFalse(content.startswith(b"\xef\xbb\xbf"))
                    with file.open(encoding="utf-8", newline="") as stream:
                        reader = csv.DictReader(stream)
                        self.assertEqual(tuple(reader.fieldnames), columns)
                        self.assertEqual(len(list(reader)), count)
            with (folder / "screen.csv").open(newline="", encoding="utf-8") as file:
                rows = {(r["year"], r["window"], r["model"]): r for r in csv.DictReader(file)}
            no_recovery = rows["2019", "CORE", "H"]
            self.assertEqual(no_recovery["peak_date"], "2019-10-31")
            self.assertEqual(no_recovery["trough_date"], "2019-11-11")
            self.assertEqual(no_recovery["recovery_date"], "")
            self.assertEqual(rows["2019", "YEAR", "H"]["end_usd"], "119347.619602")
            saved = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(saved, self.report)
        self.assertEqual({row["status"] for row in self.report["probes"]}, {"STOP"})
        count = sum(len(unittest.defaultTestLoader.getTestCaseNames(cls))
                    for cls in (TestDrawdown, TestStudy))
        self.assertEqual(count, AUTHOR_TESTS)
