from collections import Counter
from fractions import Fraction
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from api import delay, earliest, observed_months, shift_month
from run import load_inputs, main_rows, write_result
from study import Window, admission_counts, analyze, calendar_rows, check_nesting


ROOT = Path(__file__).resolve().parents[5]


def row(first, n, *, target="p9", horizon=12, end_price="positive", **scope):
    return dict(first=first, n=n, target=target, horizon=horizon, end_price=end_price, **scope)


def window(h, hits, no, censored):
    return Window(h, Counter(hits), no, censored, sum(j * n for j, n in hits.items()))


class DelayTests(unittest.TestCase):
    def test_integer_weighted_counts_and_distinct_censoring(self):
        result = delay([row("9", "2"), row(12, 3), row("CENSORED", 4), row("NO", 5)])
        self.assertEqual(result, dict(yes=5, no=5, censored=4, observed_sum=54))
        self.assertEqual(delay([]), dict(yes=0, no=0, censored=0, observed_sum=0))

    def test_structural_conflicts_raise(self):
        cases = ([row(10, -1)], [row(True, 1)], [row(13, 1)], [row("NO", 1, horizon=0)],
                 [row(10, 1), row(10, 1, horizon=60)], [row(9, 1, years=25), row(9, 1, years=35)],
                 [row(10, 1), row(2, 1, target="price")])
        for rows in cases:
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                delay(rows)

    def test_impossibly_early_returns_for_both_histories(self):
        invalid = [row(8, 1), row(9, 1, end_price="blank"),
                   row(59, 1, target="p60", horizon=120),
                   row(60, 1, target="p60", horizon=120, end_price="quote")]
        for case in invalid:
            with self.subTest(case=case), self.assertRaisesRegex(ValueError, "Невозможный месяц"):
                delay([case])
        self.assertEqual(delay([row(10, 1, end_price="blank")])["yes"], 1)
        self.assertEqual(delay([row(61, 1, target="p60", horizon=120, end_price="absent")])["observed_sum"], 61)
        self.assertEqual(earliest("price", "absent"), 1)

    def test_november_composition_cut_differs_from_december_price_cut(self):
        composition = "2021-11"
        price = "2021-12"
        self.assertEqual(observed_months("2021-02", composition), 9)
        self.assertEqual(observed_months("2021-03", composition), 8)
        self.assertEqual(observed_months("2021-03", price), 9)
        self.assertEqual(observed_months("2016-11", composition), 60)
        self.assertEqual(observed_months("2016-12", composition), 59)
        self.assertEqual(observed_months("2021-12", composition), 0)
        self.assertEqual(shift_month("2021-11", 1), "2021-12")
        days = {(line["target"], line["horizon"]): line for line in calendar_rows(composition, price)}
        self.assertEqual(days["p9", 12]["last_origin_nonpositive"], "2021-01")
        self.assertEqual(days["p60", 60]["last_origin_nonpositive"], "")
        self.assertEqual(days["p60", 120]["last_origin_nonpositive"], "2016-10")
        self.assertEqual(days["p9", 12]["last_origin_full_window"], "2020-11")


class BoundTests(unittest.TestCase):
    def test_no_censoring_gives_exact_mean_and_share(self):
        found = window(12, {9: 2}, 5, 0)
        r = admission_counts(found, "p9", "positive")
        self.assertEqual((r["yes"], r["hit_by_h_upper"]), (2, 2))
        self.assertEqual((r["mean_lower_sum"], r["mean_upper_sum"]), (78, 78))

    def test_long_censors_checked_at_short_horizon_raise_lower_mean(self):
        short = window(12, {9: 2, 12: 1}, 3, 2)
        long = window(60, {9: 2, 12: 1, 15: 1}, 1, 3)
        r = admission_counts(long, "p9", "positive", short=short)
        self.assertEqual((r["n"], r["yes"], r["no"], r["censored"]), (8, 4, 1, 3))
        self.assertEqual((r["censored_checked_short"], r["improve_short_sum"]), (1, 4))
        self.assertEqual((r["mean_lower_sum"], r["mean_upper_sum"]), (136, 285))
        self.assertEqual((r["at_history_min"], r["at_history_min_upper"], r["after_history_min"]), (2, 4, 2))
        self.assertEqual(r["hit_by_h_upper"], 7)

    def test_end_price_eliminates_censored_mass_from_upper_at_month_60(self):
        r = admission_counts(window(60, {}, 5, 4), "p60", "absent")
        self.assertEqual((r["yes"], r["no"], r["censored"]), (0, 5, 4))
        self.assertEqual((r["hit_by_h_upper"], r["no_return_by_h_confirmed"]), (0, 9))
        self.assertEqual((r["mean_lower_sum"], r["mean_upper_sum"]), (540, 540))
        self.assertEqual(r["impossible_by_history_and_end"], 9)

    def test_short_control_and_end_constraint_are_not_added_twice(self):
        short = window(60, {}, 4, 3)
        long = window(120, {61: 1}, 2, 4)
        r = admission_counts(long, "p60", "quote", short=short)
        self.assertEqual((r["mean_lower_sum"], r["mean_upper_sum"]), (545, 781))
        self.assertEqual((r["improve_short_sum"], r["improve_end_sum"]), (0, 3))
        self.assertEqual((r["at_history_min"], r["at_end_specific_min"], r["at_end_specific_min_upper"]), (0, 1, 5))

    def test_nested_horizons_reject_moved_hits_or_decreased_censoring(self):
        short = window(12, {9: 2, 12: 1}, 3, 2)
        for long in (window(60, {9: 2, 11: 1, 15: 1}, 1, 3), window(60, {9: 2, 12: 1}, 4, 1)):
            with self.subTest(long=long), self.assertRaisesRegex(ValueError, "вложенные горизонты"):
                check_nesting(short, long)


class PublishedProjectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows, cls.scope = load_inputs(ROOT)
        cls.result = analyze(cls.rows, cls.scope)
        cls.main = main_rows(cls.result)

    def test_focus_main_train_counts_and_bounds(self):
        short, long = self.main[25, "train", "P", 12], self.main[25, "train", "P", 60]
        self.assertEqual((short["n"], short["yes"], short["censored"], short["at_history_min"]), (12739, 1529, 179, 0))
        self.assertEqual((long["yes"], long["censored_checked_short"]), (3762, 776))
        self.assertEqual((long["mean_lower"], long["mean_upper"]), (Fraction(568756, 12739), Fraction(614222, 12739)))
        self.assertEqual((long["hit_share_lower"], long["hit_share_upper"]), (Fraction(3762, 12739), Fraction(4717, 12739)))
        conditional = self.main[25, "train", "Q", 60]
        self.assertEqual((conditional["n"], conditional["yes"]), (6983, 297))

    def test_focus_current_exact_at_60_and_endpoint_adjusted_upper(self):
        early, late = self.main[25, "current", "P", 60], self.main[25, "current", "P", 120]
        self.assertEqual((early["yes"], early["censored"], early["hit_by_h_upper"]), (94, 709, 169))
        self.assertEqual((early["mean_lower"], early["mean_upper"]), (60, 60))
        self.assertEqual(early["censor_only_share_upper"], Fraction(803, 4145))
        self.assertEqual((late["at_history_min"], late["after_history_min"]), (94, 146))
        self.assertEqual((late["at_end_specific_min"], late["after_end_specific_min"]), (101, 139))
        self.assertEqual((late["mean_lower"], late["mean_upper"]), (Fraction(404159, 4145), Fraction(485831, 4145)))

    def test_all_horizons_and_separate_current_common(self):
        self.assertEqual(len(self.result["admission"]), 336)
        self.assertEqual(len(self.result["price_controls"]), 504)
        for year in (25, 35, 40):
            for scenario in ("P", "Q"):
                for h in (60, 120):
                    current = self.main[year, "current", scenario, h]
                    common = self.main[year, "common", scenario, h]
                    self.assertEqual({k: v for k, v in current.items() if k != "population"},
                                     {k: v for k, v in common.items() if k != "population"})
        self.assertEqual(self.main[50, "current", "P", 120]["n"], 5451)
        self.assertEqual(self.main[50, "common", "P", 120]["n"], 5429)
        calendar = next(row for row in self.result["cohorts"] if (row["years"], row["population"]) == (50, "common"))
        self.assertEqual((calendar["first_decision"], calendar["decision_months"]), ("1977-11", 530))

    def test_empty_status_type_and_distinct_price_target(self):
        empty = next(row for row in self.result["admission"] if
                     (row["years"], row["population"], row["scenario"], row["end_price"]) == (25, "train", "P", "zero"))
        self.assertEqual((empty["n"], empty["delay_status"], empty["mean_lower"]), (0, "UNKNOWN", None))
        control = next(row for row in self.result["price_controls"] if
                       (row["years"], row["population"], row["scenario"], row["end_price"], row["horizon"]) ==
                       (25, "train", "P", "NOT_POSITIVE", 12))
        self.assertEqual((control["n"], control["yes"]), (7145, 465))

    def test_duplicate_cell_and_unknown_calendar_are_structural(self):
        with self.assertRaisesRegex(ValueError, "Дубликат"):
            analyze([*self.rows, self.rows[0]], self.scope)
        with self.assertRaisesRegex(ValueError, "Календарь"):
            analyze(self.rows, dict(self.scope, last_admission_close="2021-12"))

    def test_reproducible_outputs_keep_stop_and_unknown(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "output"
            write_result(ROOT, out)
            summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual((summary["restrictions"]["market_run"], summary["restrictions"]["actual_portfolio"]),
                             ("STOP", "UNKNOWN"))
            self.assertEqual(summary["input_frequency_rows"], 2414)
            self.assertIn("169/4145", (out / "section.md").read_text(encoding="utf-8"))
