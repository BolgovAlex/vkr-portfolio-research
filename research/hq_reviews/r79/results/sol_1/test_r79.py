import csv
import io
import json
import sys
import tempfile
import unittest
from fractions import Fraction as F
from pathlib import Path


ROLE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROLE))

from moments import analyze_signal, calculate, classify, sqrt_interval, volatility_change
from run import ACTIVE, CALENDAR, INDEX, INPUTS, RETURNS, build, isolate_signal, load_bytes, max_volatility, measure, statistics
from sources import COLUMNS, Matrix, SourceIssue, active_for, digest_matrix, prepare_matrix, read_panel


ROOT = ROLE.parents[4]


def load_panel(values, returns=None):
    source = {year: values[path] for year, path in RETURNS.items()} if returns is None else returns
    return read_panel(values[CALENDAR], values[ACTIVE], values[INDEX], source)


def synthetic_rows():
    return [dict(scenario=str(k), **{column: "0" for column in COLUMNS}) for k in range(1, 61)]


class SourceTests(unittest.TestCase):
    def test_group_scope_and_all_pinned_inputs(self):
        values, hashes, issues = load_bytes(ROOT)
        self.assertEqual(values.keys(), set(INPUTS))
        self.assertEqual(len(values), len(hashes))
        self.assertEqual(issues, [])
        self.assertFalse(any("ledger" in key or "holdings" in key for key in hashes))
        panel = load_panel(values)
        self.assertEqual((len(panel), sum(len(source.matrices) for source in panel.values())), (36, 144))
        source = panel["2019", "2018-12-31"]
        self.assertEqual(source.ids[0], "CUSIP.018802108")
        self.assertEqual(len(source.ids), 16)
        self.assertEqual(source.matrices["history", "once"].sha256,
                         "680d1b02d9d41f474d63102cae6639b554c040c0eed9b9da96d5c463d845f87d")
        self.assertEqual([key for key, source in panel.items() if source.replaced], [("2021", "2021-08-31")])

    def test_absence_and_changed_file_produce_different_statuses(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            self.assertEqual(build(root)["summary.json"]["status"], "UNKNOWN")
            path = root / RETURNS["2019"]
            path.parent.mkdir(parents=True)
            path.write_bytes(b"signal,method,mode,scenario\n")
            summary = build(root)["summary.json"]
            self.assertEqual(summary["status"], "STOP")
            self.assertTrue(any(row["key"] == RETURNS["2019"].as_posix() and row["status"] == "STOP"
                                for row in summary["issues"]))

    def test_scenario_reorder_and_repeat_stop_missing_row_unknown(self):
        rows = synthetic_rows()
        sha = digest_matrix([(0.0,) * 16] * 60)
        for damaged, expected in ((rows[1:], "UNKNOWN"), (rows[:1] + rows, "STOP"),
                                  (rows[1:2] + rows[:1] + rows[2:], "STOP")):
            with self.subTest(expected=expected):
                with self.assertRaises(SourceIssue) as blocked:
                    prepare_matrix(damaged, [sha], "sample")
                self.assertEqual(blocked.exception.details["status"], expected)

    def test_invalid_simple_return_and_changed_binary64(self):
        sha = digest_matrix([(0.0,) * 16] * 60)
        for value in ("nan", "inf", "-1.001", "0.001"):
            with self.subTest(value=value):
                rows = synthetic_rows()
                rows[10]["r06"] = value
                with self.assertRaises(SourceIssue) as blocked:
                    prepare_matrix(rows, [sha], "sample")
                self.assertEqual(blocked.exception.details["status"], "STOP")
                if value == "0.001":
                    self.assertIn("Отпечаток", blocked.exception.details["reason"])

    def test_active_order_and_membership_are_required(self):
        rows = [dict(ordinal=str(i), security_id=f"SYNTHETIC_{i:02d}", replaced="0") for i in range(1, 17)]
        for damaged, expected in ((rows[:-1], "UNKNOWN"), (rows[1:2] + rows[:1] + rows[2:], "STOP"),
                                  (rows[:-1] + [dict(rows[-1], security_id=rows[0]["security_id"])], "STOP")):
            with self.subTest(expected=expected):
                with self.assertRaises(SourceIssue) as blocked:
                    active_for(damaged, "sample")
                self.assertEqual(blocked.exception.details["status"], expected)


class MomentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        values, _, _ = load_bytes(ROOT)
        cls.panel = load_panel(values)

    def test_exact_covariance_against_fraction_from_the_source_floats(self):
        matrix = self.panel["2019", "2018-12-31"].matrices["history", "once"]
        result = calculate(matrix)
        x = tuple(F.from_float(row[0]) for row in matrix.rows)
        y = tuple(F.from_float(row[5]) for row in matrix.rows)
        mu_x, mu_y = sum(x) / 60, sum(y) / 60
        expected = sum((a - mu_x) * (b - mu_y) for a, b in zip(x, y, strict=True)) / 60
        self.assertEqual(F(result.mean_num[0], result.mean_denom), mu_x)
        self.assertEqual(F(result.covariance_num[0][5], result.covariance_denom), expected)
        self.assertEqual(result.covariance_num[0][5], result.covariance_num[5][0])

    def test_opposite_covariances_at_unchanged_marginals(self):
        def case(sign):
            rows = ((0.5, sign * 0.5, *((0.0,) * 14)), (-0.5, -sign * 0.5, *((0.0,) * 14))) * 30
            return calculate(Matrix(rows, digest_matrix(rows)))

        positive, negative = case(1), case(-1)
        self.assertEqual(positive.diagonal_bp2, negative.diagonal_bp2)
        self.assertEqual((positive.mean_bp, negative.mean_bp), (0, 0))
        self.assertEqual((positive.var_bp2, negative.var_bp2), (250_000, 0))
        self.assertEqual((positive.off_diagonal_bp2, negative.off_diagonal_bp2), (125_000, -125_000))

    def test_cash_weight_keeps_gross_positive_at_total_stock_loss(self):
        rows = ((-1.0,) * 16,) * 60
        result = calculate(Matrix(rows, digest_matrix(rows)))
        self.assertEqual(result.mean_bp, -8_000)
        self.assertEqual(result.var_bp2, 0)
        self.assertTrue(all(1 + r == F(1, 5) for r in result.scenario_returns))

    def test_exact_classification_distinguishes_equality_and_tiny_changes(self):
        tiny = F(1, 2**200)
        for inputs, expected in (((tiny, -tiny), "B_STRICT"), ((-tiny, tiny), "H_STRICT"),
                                 ((tiny, 0), "B_WEAK"), ((0, tiny), "H_WEAK"),
                                 ((tiny, tiny), "TRADEOFF_HIGHER_MEAN"), ((-tiny, -tiny), "TRADEOFF_LOWER_MEAN"),
                                 ((F(), F()), "EQUAL")):
            with self.subTest(expected=expected):
                self.assertEqual(classify(*inputs), expected)

    def test_sqrt_rounding_is_bracketed_and_equal_volatility_exact(self):
        for val in (F(), F(16), F(2), F(37, 19)):
            lo, hi = sqrt_interval(val)
            self.assertLessEqual(lo**2, val)
            self.assertGreaterEqual(hi**2, val)
            self.assertLessEqual(hi - lo, F(1, 10**30))
        self.assertEqual(volatility_change(F(2), F(2))[2], (0, 0))


class PanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.values, _, _ = load_bytes(ROOT)
        cls.panel = load_panel(cls.values)
        cls.summary, cls.moments, cls.scenarios, cls.terms, cls.comparisons = measure(cls.panel)

    def test_every_matrix_and_every_term_is_exported(self):
        self.assertEqual((len(self.moments), len(self.scenarios), len(self.terms), len(self.comparisons)),
                         (144, 8_640, 72 * 136, 72))
        for mode in ("once", "separate"):
            key = "2019", "2018-12-31"
            moments, comparisons, terms = analyze_signal(key, self.panel)
            comparison = comparisons[mode]
            for method, name in (("history", "history_bp2"), ("boosted_market", "boosted_bp2")):
                self.assertEqual(sum(row[name] for row in terms[mode]), moments[method, mode].var_bp2)
            self.assertEqual(sum(row["change_bp2"] for row in terms[mode]), comparison["delta_var_bp2"])
            self.assertEqual(comparison["delta_diagonal_bp2"] + comparison["delta_off_bp2"], comparison["delta_var_bp2"])

    def test_change_in_covariance_risk_direction_and_maximum(self):
        dates = self.summary["covariance_dependent"]
        self.assertEqual([(row["signal"], row["mode"]) for row in dates], [("2020-05-29", "once"), ("2020-05-29", "separate")])
        for row in dates:
            self.assertGreater(row["delta_diagonal_bp2"], 0)
            self.assertLess(row["delta_var_bp2"], 0)
            self.assertEqual((row["class_full"], row["class_diagonal"]), ("TRADEOFF_LOWER_MEAN", "H_STRICT"))
        for mode in ("once", "separate"):
            peak = self.summary["largest_volatility_change"][mode]
            self.assertEqual((peak["status"], peak["tied"]), ("OK", False))
            witness = peak["comparisons"][0]
            self.assertEqual(witness["signal"], "2020-03-31")
            low, high = witness["delta_volatility_bounds_bp"]
            self.assertTrue(F("304.477025") < low < high < F("304.477027"))

    def test_dominance_and_agreement_counts(self):
        expected = {"2019": (3, 1, 0, 8), "2020": (2, 0, 2, 8), "2021": (0, 0, 0, 12), "all": (5, 1, 2, 28)}
        classes = ("B_STRICT", "H_STRICT", "TRADEOFF_HIGHER_MEAN", "TRADEOFF_LOWER_MEAN")
        for stats in self.summary["statistics"]:
            self.assertEqual(tuple(stats["full"][key] for key in classes), expected[stats["year"]])
            self.assertEqual(stats["full"]["UNKNOWN"], 0)
        self.assertEqual(self.summary["arithmetic_agreement"]["same_sign_dates"], 36)

    def test_earlier_signal_independent_of_real_different_future_slice(self):
        earlier, later = ("2019", "2019-01-31"), ("2021", "2021-08-31")
        expected = isolate_signal(earlier, self.panel)
        replaced = dict(self.panel)
        replaced[later] = self.panel[earlier]
        self.assertEqual(analyze_signal(earlier, replaced), expected)
        del replaced[later]
        self.assertEqual(analyze_signal(earlier, replaced), expected)

    def test_one_missing_matrix_only_censors_dependent_comparison(self):
        returns = {year: self.values[path] for year, path in RETURNS.items()}
        lines = returns["2019"].splitlines(keepends=True)
        returns["2019"] = b"".join([lines[0], *lines[2:]])
        partial = load_panel(self.values, returns)
        key = "2019", "2018-12-31"
        self.assertIsNone(partial[key].matrices.get(("history", "once")))
        self.assertEqual(partial[key].issues[0]["status"], "UNKNOWN")
        _, comparisons, _ = analyze_signal(key, partial)
        self.assertEqual((comparisons["once"]["status"], comparisons["separate"]["status"]), ("UNKNOWN", "OK"))
        observed = [dict(row) for row in self.comparisons]
        observed[0] = dict(year=key[0], signal=key[1], mode="once", status="UNKNOWN")
        stats = statistics(observed)[0]
        self.assertEqual((stats["known_signals"], stats["full"]["UNKNOWN"], stats["mean_delta_mean_bp"]), (11, 1, None))

    def test_unknown_max_when_comparison_grid_is_incomplete(self):
        self.assertEqual(max_volatility([self.comparisons[0], {"status": "UNKNOWN"}])["status"], "UNKNOWN")

    def test_exact_file_formats_and_required_deliverables(self):
        files = build(ROOT)
        self.assertEqual(set(files), {"summary.json", "moments.jsonl", "scenarios.csv", "variance_terms.csv",
                                      "signals.csv", "pair_leaders.csv", "section.md"})
        first = json.loads(files["moments.jsonl"].splitlines()[0])
        self.assertEqual((len(first["security_ids"]), len(first["covariance_numerators"])), (16, 16))
        self.assertIsInstance(first["covariance_numerators"][0][0], str)
        quotes = csv.DictReader(io.StringIO(files["scenarios.csv"]))
        row = next(quotes)
        self.assertEqual(F(row["gross_multiplier"]), 1 + F(row["basket_return"]))
        self.assertEqual(F(row["scenario_weight"]), F(1, 60))
        self.assertIn("2020-05-29", files["section.md"])


if __name__ == "__main__":
    unittest.main()
