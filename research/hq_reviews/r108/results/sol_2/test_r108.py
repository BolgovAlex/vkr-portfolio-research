import copy
import csv
from fractions import Fraction
import json
from pathlib import Path
import tempfile
import unittest

import history
import retrospective
import run


REPO = Path(__file__).resolve().parents[5]


def month(ym, signal, full, status="OK"):
    return dict(return_month=ym, signal=signal, status=status, n=10, positive=9,
                tail21=8, tail63=7, tail126=6, full=full, signed=9, panel1=20, panel62=8)


class InputTest(unittest.TestCase):
    def assert_rejection(self, message, function, *args):
        with self.assertRaises(ValueError) as error:
            function(*args)
        self.assertEqual(str(error.exception), message)

    def test_calendar_crosses_year_and_preserves_input(self):
        raw = [month("2020-12", "2020-11-30", 5), month("2021-01", "2020-12-31", 4)]
        saved = copy.deepcopy(raw)
        rows = history.normalize_months(raw)
        self.assertEqual(rows, saved)
        self.assertEqual(raw, saved)
        self.assertEqual(history.month_number("2021-01") - history.month_number("2020-12"), 1)
        self.assert_rejection("STOP calendar/signal/2021-01-29", history.normalize_months,
                              [{**rows[1], "signal": "2021-01-29"}])
        self.assert_rejection("STOP calendar/2020-12/order", history.normalize_months, raw[::-1])
        self.assert_rejection("UNKNOWN calendar/2021-02/gap", history.normalize_months,
                              [raw[0], month("2021-02", "2021-01-29", 4)])

    def test_unknown_session_keeps_only_independent_values(self):
        raw = [month("2021-01", "2020-12-31", 4, "UNKNOWN")]
        rows = history.normalize_months(raw)
        self.assertEqual(raw[0]["full"], 4)
        self.assertEqual((rows[0]["panel1"], rows[0]["panel62"]), (20, 8))
        self.assertTrue(all(rows[0][field] is None for field in history.FIELDS))
        self.assertIsNone(history.history_stats(rows, "full")["pairs"])
        self.assertIsNone(history.history_stats(rows, "n")["pairs"])
        self.assertEqual(history.history_stats(rows, "panel1")["pairs"], 20)

    def test_signed_is_separate_and_widths_are_nested(self):
        valid = month("2021-01", "2020-12-31", 4)
        history.normalize_months([{**valid, "positive": 8, "signed": 10}])
        self.assert_rejection("STOP 2021-01/price_nesting", history.normalize_months, [{**valid, "full": 7}])
        self.assert_rejection("STOP 2021-01/signed_nesting", history.normalize_months, [{**valid, "signed": 3}])
        self.assert_rejection("STOP 2021-01/positive", history.normalize_months, [{**valid, "positive": True}])

    def test_median_exact_and_first_minimum_signal(self):
        rows = history.normalize_months([
            month("2020-12", "2020-11-30", 4), month("2021-01", "2020-12-31", 5),
            month("2021-02", "2021-01-29", 4), month("2021-03", "2021-02-26", 6),
        ])
        result = history.history_stats(rows, "full")
        self.assertEqual((result["pairs"], result["minimum"], result["median"]), (19, 4, Fraction(9, 2)))
        self.assertEqual((result["first_min_signal"], result["n_pairs"], result["lost_from_n"]),
                         ("2020-11-30", 40, 21))
        self.assertIsNone(history.history_stats(rows, "panel62")["lost_from_n"])

    def test_threshold_intervals_and_unknown_upper_bound(self):
        values = (600, 600, None, 590, 600)
        rows = [dict(return_month=f"2021-{i:02d}", signal=f"s{i}", full=value) for i, value in enumerate(values, 1)]
        answer = history.threshold_history(rows, "full", 600, 2)
        self.assertEqual((answer["status"], answer["ending_months"], answer["ending_from"]), ("UNKNOWN", 1, "2021-05"))
        self.assertEqual((answer["ending_previous_month"], answer["ending_previous_reason"]), ("2021-04", "BELOW_THRESHOLD"))
        self.assertEqual((answer["longest_months"], answer["longest_possible_months"]), (2, 3))
        self.assertEqual((answer["first_unpassed_month"], answer["first_unpassed_reason"]), ("2021-03", "UNKNOWN"))
        self.assertEqual((answer["reserved_passing_months"], answer["reserved_width_status"]), (2, "WIDTH_OK"))
        ending_unknown = history.threshold_history(rows[:3], "full", 600, 0)
        self.assertEqual((ending_unknown["ending_months"], ending_unknown["ending_possible_months"]), (0, 3))

    def test_calendar_years_and_training_are_distinct(self):
        rows = [dict(return_month=f"{year}-{i:02d}", signal=f"{year}-{i:02d}", full=600)
                for year in (2019, 2020, 2021) for i in range(1, 13)]
        rows[5]["full"] = 590
        answer = history.threshold_history(rows, "full", 600, 12)
        self.assertEqual((answer["ending_months"], answer["ending_full_years"], answer["ending_from"]), (30, 2, "2019-07"))
        self.assertEqual((answer["after_reserve_passing_years"], answer["ending_after_training_full_years"]), (2, 1))
        self.assertEqual((answer["reserved_width_status"], answer["reserved_passing_months"]), ("BELOW_THRESHOLD", 11))
        self.assertEqual(answer["after_reserve_passing_calendar_years"], "2020|2021")


class TerminalTest(unittest.TestCase):
    def setUp(self):
        self.rows = [
            dict(signal="2020-12-31", return_month="2021-01", n=3, positive=2, full=1),
            dict(signal="2021-01-29", return_month="2021-02", n=3, positive=2, full=1),
        ]
        self.raw = [dict(signal=row["signal"], kept=3, positive_kept=2, full_kept=1) for row in self.rows]

    def test_same_marginals_admit_different_fixed_positive_sizes(self):
        windows = dict(years=1, unique_ids=3, always=3, both_ends=3, ever_full=1, always_full=1)
        terminal = retrospective.align_terminal(self.rows, self.raw)
        bounds = retrospective.fixed_bounds(self.rows, terminal, windows)
        self.assertEqual(bounds["n"], dict(fixed_lower=3, fixed_upper=3))
        self.assertEqual(bounds["full"], dict(fixed_lower=1, fixed_upper=1))
        self.assertEqual(bounds["positive"], dict(fixed_lower=1, fixed_upper=2))
        one = ({"A", "B"}, {"A", "C"})
        two = ({"A", "B"}, {"A", "B"})
        self.assertEqual((tuple(map(len, one)), tuple(map(len, two))), ((2, 2), (2, 2)))
        self.assertEqual((len(one[0] & one[1]), len(two[0] & two[1])), (1, 2))
        self.assertEqual(retrospective.fixed_comparison(2, 1, 2, 2), "UNKNOWN")
        self.assertEqual(retrospective.fixed_comparison(2, 1, 1, 2), "MONTHLY_ONLY")

    def test_terminal_scope_and_missing_final_counts(self):
        with self.assertRaisesRegex(ValueError, "^UNKNOWN terminal/2021-01-29$"):
            retrospective.align_terminal(self.rows, self.raw[:1])
        with self.assertRaisesRegex(ValueError, "^STOP terminal/2021-01-29/full_kept$"):
            retrospective.align_terminal(self.rows, [self.raw[0], {**self.raw[1], "full_kept": 0}])
        aligned = retrospective.align_terminal(self.rows, [{**self.raw[0], "full_kept": None}, self.raw[1]])
        answer = retrospective.terminal_total(aligned, "full")
        self.assertEqual((answer["status"], answer["months"], answer["known_months"]), ("UNKNOWN", 2, 1))
        self.assertIsNone(answer["lost"])
        self.assertIsNone(run.percent(0, 0))
        unknown_final = [{**self.rows[0]}, {**self.rows[1], "n": None}]
        affected = retrospective.align_terminal(unknown_final, self.raw)
        self.assertTrue(all(row["status"] == "UNKNOWN" and row["kept"] is None for row in affected))


class ResultsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables, cls.summary = run.calculate(REPO)

    def test_complete_table_and_price_width_without_terminal_file(self):
        self.assertEqual({name: len(rows) for name, rows in self.tables.items()}, {
            "history": 28, "thresholds": 140, "panel": 16, "terminal": 12, "terminal_months": 1800, "fixed": 60,
        })
        with tempfile.TemporaryDirectory() as temp:
            isolated = Path(temp)
            monthly = isolated / "shared/months.csv"
            monthly.parent.mkdir()
            monthly.write_bytes((REPO / run.TASK / "shared/months.csv").read_bytes())
            self.assertFalse((isolated / "reference/terminal.csv").exists())
            rows = run.read_months(isolated, history)
            _, widths, thresholds, _ = run.price_tables(rows, history)
        self.assertEqual(widths, self.tables["history"])
        self.assertEqual(thresholds, self.tables["thresholds"])

    def test_25y_counts_and_independent_panel(self):
        rows = {(row["years"], row["field"]): row for row in self.tables["history"]}
        full = rows[25, "full"]
        self.assertEqual((full["pairs"], full["minimum"], full["median"], full["first_min_signal"],
                          full["lost_from_n"]), (968_556, 2884, "3191.5", "2012-10-31", 438_051))
        self.assertEqual(rows[25, "n"]["pairs"], 1_406_607)
        panel = {(row["years"], row["field"]): row for row in self.tables["panel"]}
        self.assertEqual((panel[25, "panel1"]["pairs"], panel[25, "panel62"]["pairs"]), (2_364_461, 1_586_827))

    def test_four_window_reserves_and_terminal_runs(self):
        rows = {(row["years"], row["threshold"]): row for row in self.summary["full_thresholds"]}
        for years, threshold, after in ((25, 2500, 20), (35, 1000, 30), (40, 1000, 35), (50, 500, 45)):
            row = rows[years, threshold]
            self.assertEqual((row["ending_full_years"], row["reserved_months"], row["after_reserve_passing_years"]),
                             (years, 60, after))
        row = rows[50, 3000]
        self.assertEqual((row["ending_from"], row["ending_previous_signal"], row["ending_months"],
                          row["longest_from"], row["longest_through"], row["longest_months"]),
                         ("2014-09", "2014-07-31", 88, "1996-07", "2011-10", 184))
        self.assertEqual((row["ending_after_training_from"], row["ending_after_training_full_years"]),
                         ("2019-09", 2))
        self.assertEqual(rows[50, 2500]["ending_after_training_full_years"], 23)
        self.assertEqual(rows[50, 1000]["ending_after_training_full_years"], 38)

    def test_terminal_loss_and_monthly_only_width(self):
        totals = {(row["years"], row["field"]): row for row in self.tables["terminal"]}
        self.assertEqual((totals[25, "full"]["lost"], totals[25, "full"]["loss_pct"]), (471_093, "48.638695"))
        self.assertTrue(all(row["lost"] == 0 for row in self.tables["terminal_months"] if row["return_month"] == "2021-12"))
        fixed = {(row["years"], row["field"], row["threshold"]): row for row in self.tables["fixed"]}
        self.assertEqual((fixed[25, "full", 500]["status"], fixed[25, "full", 1000]["status"]),
                         ("FIXED_WIDTH", "MONTHLY_ONLY"))
        self.assertEqual((fixed[25, "positive", 1000]["fixed_lower"], fixed[25, "positive", 1000]["fixed_upper"]),
                         (558, 1098))
        self.assertTrue(all(fixed[years, "full", 500]["status"] == "MONTHLY_ONLY" for years in (35, 40, 50)))

    def test_outputs_keep_contract_and_market_statuses(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp)
            run.build(REPO, output)
            with (output / "history.csv").open(newline="", encoding="utf-8") as file:
                reader = csv.reader(file)
                self.assertEqual(next(reader)[:6], ["years", "field", "months", "pairs", "minimum", "first_min_signal"])
                self.assertEqual(sum(1 for _ in reader), 28)
            result = json.loads((output / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual((result["market_admission"], result["market_result"], result["training_eligibility"]),
                             ("STOP", "UNKNOWN", "UNKNOWN"))
