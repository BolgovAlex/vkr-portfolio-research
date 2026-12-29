"""Авторские проверки точных отношений, окон, цензуры и рисунка"""

import csv
from fractions import Fraction
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree

from run import AUTHOR_TESTS, run
from study import PAIRS, PANEL_FIELDS, R94, WINDOWS, YEARS, build, calculate, read_table
from trajectory import book_trace, pair_trace


ROOT = Path(__file__).resolve().parents[5]


def days(length):
    return [f"2000-01-{i:02d}" for i in range(1, length + 1)]


def path(*levels):
    return book_trace(days(len(levels)), levels)


class TestTrace(unittest.TestCase):
    def test_normalization_uses_own_initial_value(self):
        comparison = pair_trace(path(200, 210, 230), path(100, 109, 113))
        self.assertEqual(comparison.capital_gap, (0, Fraction("-0.04"), Fraction("0.02")))
        left = comparison.lags[0]
        self.assertEqual((left.side, left.first, left.last, left.strict_lead), ("LEFT", 1, 1, 2))

    def test_latest_equal_high_and_first_equal_trough(self):
        book = path(100, 110, 110, 99, 110, 99, 111)
        self.assertEqual(book.depth, Fraction("0.1"))
        self.assertEqual((book.worst.peak, book.worst.trough, book.worst.recovery), (2, 3, 4))
        self.assertEqual(book.levels[book.worst.peak], book.levels[book.worst.recovery])

    def test_maximum_recovery_can_be_unobserved(self):
        book = path(100, 110, 80, 109)
        self.assertEqual((book.worst.first, book.worst.last, book.worst.recovery), (2, 3, None))
        self.assertEqual(book.worst.trough, 2)

    def test_zero_drawdown_and_equal_capital_are_observed(self):
        book = path(100, 100, 101, 105)
        compare = pair_trace(book, path(200, 200, 202, 210))
        self.assertEqual(book.depth, 0)
        self.assertIsNone(book.worst)
        self.assertEqual(compare.capital_gap, (0, 0, 0, 0))
        self.assertEqual(compare.lags, ())

    def test_tie_breaks_lag_and_strict_lead_can_be_later(self):
        comparison = pair_trace(path(100, 98, 100, 99, 104), path(100, 100, 100, 100, 100))
        left1, left2, right = comparison.lags
        self.assertEqual((left1.first, left1.last, left1.parity_or_lead, left1.strict_lead, left1.days),
                         (1, 1, 2, 4, 1))
        self.assertEqual((left2.first, left2.parity_or_lead, left2.strict_lead), (3, 4, 4))
        self.assertEqual((right.side, right.first, right.last, right.parity_or_lead, right.strict_lead),
                         ("RIGHT", 4, 4, None, None))

    def test_tie_can_close_lag_without_strict_recovery(self):
        comparison = pair_trace(path(100, 99, 100), path(100, 100, 100))
        single, = comparison.lags
        self.assertEqual(single.parity_or_lead, 2)
        self.assertIsNone(single.strict_lead)

    def test_separate_maxima_and_joint_difference(self):
        l, r = path(100, 110, 100, 115), path(100, 105, 107, 90)
        compare = pair_trace(l, r)
        self.assertLess(l.depth - r.depth, 0)
        self.assertEqual(max(compare.dd_gap), Fraction(1, 11))
        self.assertEqual(min(compare.dd_gap), -Fraction(17, 107))

    def test_invalid_or_mismatched_closes_fail(self):
        with self.assertRaises(ValueError):
            path(100, 0)
        with self.assertRaises(ValueError):
            book_trace(["2000-01-02", "2000-01-01"], [100, 100])
        with self.assertRaises(ValueError):
            pair_trace(path(100, 101), path(100, 101, 102))


class TestStudy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables, cls.books, cls.pairs, _ = calculate(ROOT)
        cls.panel = {(r["year"], r["window"], r["pair"]): r for r in cls.tables["panel"]}
        cls.raw_days = list(read_table(ROOT / R94 / "shared/days.csv"))
        cls.raw_windows = list(read_table(ROOT / R94 / "shared/windows.csv"))

    def reduced(self, days=None, windows=None):
        rows, _, _ = build(self.raw_days if days is None else days, self.raw_windows if windows is None else windows)
        return {(r["year"], r["window"], r["pair"]): r for r in rows}

    def test_panel_contract_order_and_day_counts(self):
        keys = [(year, window, f"{a}-{b}") for year in YEARS for window in WINDOWS for a, b in PAIRS]
        self.assertEqual(list(self.panel), keys)
        self.assertEqual(len(keys), 135)
        self.assertTrue(all(row["status"] == "OK" for row in self.panel.values()))
        for row in self.panel.values():
            self.assertEqual(row["left_behind_days"] + row["right_behind_days"] + row["equal_days"], row["closes"])
            self.assertIsInstance(row["dd_left_q"], Fraction)
        self.assertEqual(self.panel["2019", "YEAR", "B-M"]["left_behind_days"], 250)

    def test_missing_one_book_only_limits_dependent_comparisons(self):
        key = ("2020", "B", "2020-03-23")
        split = [r for r in self.raw_days if (r["year"], r["model"], r["date"]) != key]
        panel = self.reduced(days=split)
        broken = panel["2020", "YEAR", "B-M"]
        self.assertEqual(broken["status"], "UNKNOWN")
        self.assertIn("2020-03-23", broken["reason"])
        self.assertNotIn("dd_left_q", broken)
        self.assertEqual(broken["dd_right_q"], self.panel["2020", "YEAR", "B-M"]["dd_right_q"])
        self.assertEqual(panel["2020", "YEAR", "H-M"], self.panel["2020", "YEAR", "H-M"])
        self.assertEqual(panel["2019", "YEAR", "B-M"], self.panel["2019", "YEAR", "B-M"])

    def test_duplicate_close_is_stop_with_other_pair_preserved(self):
        row = next(r for r in self.raw_days if
                   (r["year"], r["model"], r["date"]) == ("2020", "B", "2020-03-23"))
        panel = self.reduced(days=[*self.raw_days, row])
        self.assertEqual(panel["2020", "YEAR", "B-M"]["status"], "STOP")
        self.assertEqual(panel["2020", "YEAR", "H-M"]["status"], "OK")

    def test_disagreeing_paired_boundaries_fail_locally(self):
        date = "2020-01-03"
        actual = next(r["nav_usd"] for r in self.raw_days
                      if (r["year"], r["model"], r["date"]) == ("2020", "B", date))
        shifted = [dict(r, start=date, start_usd=actual)
                   if (r["year"], r["window"], r["model"]) == ("2020", "CORE", "B") else r
                   for r in self.raw_windows]
        panel = self.reduced(windows=shifted)
        self.assertEqual(panel["2020", "CORE", "B-M"]["status"], "STOP")
        self.assertEqual(panel["2020", "CORE", "H-M"]["status"], "OK")
        self.assertEqual(panel["2020", "YEAR", "B-M"]["status"], "OK")

    def test_known_simultaneous_extreme_and_yearly_gap(self):
        row = self.panel["2020", "YEAR", "B-M"]
        published = 1 - Fraction("109908.8174700") / Fraction("111474.8715890")
        self.assertEqual(row["max_daily_dd_gap_date"], "2020-06-30")
        self.assertEqual(row["max_daily_dd_gap_q"], published)
        self.assertLess(row["separate_max_dd_gap_q"], 0)
        self.assertEqual(row["end_capital_gap_q"], Fraction("3546.165276") / 100_000)

    def test_winner_can_lag_and_recover_its_lead(self):
        result = {(row["year"], row["winner"], row["alternative"]): row for row in self.tables["year_winners"]}
        m = result["2020", "B", "M"]
        h = result["2020", "B", "H"]
        self.assertEqual((h["behind_days"], m["behind_days"]), (60, 58))
        self.assertEqual((m["longest_behind_days"], m["longest_start"], m["longest_end"]),
                         (18, "2020-08-27", "2020-09-22"))
        self.assertEqual(m["longest_strict_lead_date"], "2020-09-23")

    def test_local_reset_and_annual_episode_truncation(self):
        reset = next(r for r in self.tables["boundaries"]
                     if (r["year"], r["window"], r["pair"]) == ("2020", "4", "B-M"))
        expected = 1 - Fraction("94143.0498670") / Fraction("103652.890785")
        self.assertEqual((reset["right_max_reset_q"], reset["right_local_dd_on_reset_q"]), (expected, 0))
        self.assertEqual((reset["right_year_peak_on_reset"], reset["right_reset_date"]), ("2020-01-28", "2020-04-01"))
        cut = next(r for r in self.tables["lag_boundary_cuts"]
                   if (r["year"], r["window"], r["pair"], r["annual_end"]) == ("2020", "CORE", "B-M", "2020-12-31"))
        self.assertEqual((cut["annual_days"], cut["intersect_days"], cut["cut_right_days"]), (57, 36, 21))
        self.assertIsNone(cut["year_exit_date"])

    def test_empty_recovery_is_preserved_in_annual_output(self):
        data = {(r["year"], r["model"]): r for r in self.tables["drawdown_episodes"]
                if r["window"] == "YEAR" and r["is_window_max"] == 1}
        self.assertEqual((data["2019", "B"]["recovery_status"], data["2019", "B"]["recovery_date"]),
                         ("UNKNOWN", None))
        self.assertEqual((data["2020", "B"]["recovery_date"], data["2020", "M"]["recovery_date"]),
                         ("2020-04-08", "2020-04-14"))
        self.assertEqual((data["2020", "B"]["trough_to_recovery_sessions"],
                          data["2020", "M"]["trough_to_recovery_sessions"]), (12, 15))

    def test_output_header_svg_and_probes(self):
        with TemporaryDirectory() as work:
            folder = Path(work) / "output"
            run(ROOT, folder)
            with (folder / "panel.csv").open(newline="", encoding="utf-8") as file:
                reader = csv.DictReader(file)
                self.assertEqual(reader.fieldnames[:len(PANEL_FIELDS)], list(PANEL_FIELDS))
                self.assertEqual(len(list(reader)), 135)
            svg = ElementTree.parse(folder / "figure_b_m.svg").getroot()
            self.assertEqual(svg.attrib["role"], "img")
            ns = "{http://www.w3.org/2000/svg}"
            self.assertEqual(len(svg.findall(f".//{ns}polyline")), 9)
            summary = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["panel_status"], {"OK": 135})
            self.assertEqual({row["status"] for row in summary["refusal_probes"].values()}, {"STOP", "UNKNOWN"})
        count = sum(len(unittest.defaultTestLoader.getTestCaseNames(cls)) for cls in (TestTrace, TestStudy))
        self.assertEqual(count, AUTHOR_TESTS)
