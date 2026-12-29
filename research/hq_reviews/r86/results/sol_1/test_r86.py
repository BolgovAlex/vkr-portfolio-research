"""Авторские проверки изоляции истории, парных ошибок и строгой границы R86"""

from collections import Counter
from dataclasses import replace
from fractions import Fraction as F
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


from imputation import ISSUE_CAP, METHODS, account_error_bound, estimate_prior, signed_error_bp
from inputs import InputError, Sample, indexed, prior_prices, read_samples, session_history
from report import decimal, date_summary
from run import check_baseline
from study import date_bounds, distribution, gap_rows, mask_errors, mask_rows, metrics


ROOT = Path(__file__).resolve().parents[5]


class FormulaTests(unittest.TestCase):
    def test_missing_input_prints_and_records_stop(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            output = root / "output"
            command = [sys.executable, "-I", "-B", str(Path(__file__).with_name("run.py")), str(root), str(output)]
            result = subprocess.run(command, capture_output=True, text=True, check=False)
            self.assertEqual(result.returncode, 1)
            self.assertIn("STOP", result.stderr)
            saved = json.loads((output / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["status"], "STOP")
            self.assertTrue(saved["issues"][0]["key"].endswith("/sol_1.sha256"))

    def test_equal_prices_and_fractional_mean(self):
        same = estimate_prior([250] * 5)
        self.assertEqual(same.prices(), {method: 250 for method in METHODS})
        self.assertEqual(account_error_bound({str(i): F(0) for i in range(16)}).direction, "ZERO")
        unequal = estimate_prior([250, 250, 251, 250, 500])
        self.assertEqual(unequal.prices(), {"PREV": 500, "MEAN5": F(1501, 5), "MED5": 250})

    def test_missing_slot_blocks_five_even_with_older_prices(self):
        missing = estimate_prior([120, 110, 102, None, 104, 112])
        self.assertEqual(missing.reason, "MISSING_HISTORY")
        self.assertEqual(missing.prices(), {"PREV": 112, "MEAN5": None, "MED5": None})
        self.assertEqual(estimate_prior([100, 101, 102, 103]).reason, "INSUFFICIENT_HISTORY")
        self.assertEqual(estimate_prior([100, 101, 102, 103, None]).previous, None)
        self.assertEqual(estimate_prior([None, 100, 101, 102, 103, 104]).median, 102)
        for bad in (0, -1, True):
            with self.assertRaises(ValueError):
                estimate_prior([100, bad, 101])

    def test_same_date_future_and_other_window_are_inaccessible(self):
        key = ("2021", "2021-08-31", "2021-09-02", "SYN_A")
        mark = {("2021", "2021-08-31", "2021-08-31", "SYN_A"): 101}
        source = {
            ("2021", "2021-07-30", "2021-08-31", "SYN_A"): 999,
            ("2021", "2021-08-31", "2021-09-01", "SYN_A"): 105,
            ("2021", "2021-08-31", "2021-09-01", "SYN_B"): 800,
        }
        original = prior_prices(key, ("2021-08-31", "2021-09-01"), mark, source)
        future = dict(source)
        future[key] = 123456
        future["2021", "2021-08-31", "2021-09-03", "SYN_A"] = 1
        self.assertEqual(original, (101, 105))
        self.assertEqual(prior_prices(key, ("2021-08-31", "2021-09-01"), mark, future), original)
        del source["2021", "2021-08-31", "2021-09-01", "SYN_A"]
        self.assertEqual(prior_prices(key, ("2021-08-31", "2021-09-01"), mark, source), (101, None))

    def test_one_error_only_and_scale_at_true_price(self):
        vector = {str(i): F(0) for i in range(16)}
        vector["7"] = F(-100)
        bound = account_error_bound(vector)
        self.assertEqual((bound.up, bound.down, bound.absolute, bound.direction), (0, 10, 10, "DOWN"))
        self.assertEqual(bound.down_ids, ("7",))
        self.assertEqual(signed_error_bp(1001, 1000), 10)
        self.assertEqual(signed_error_bp(10_001, 10_000), 1)
        self.assertEqual(signed_error_bp(10_100, 10_000) * ISSUE_CAP, 10)

    def test_compensation_does_not_cancel_worst_direction(self):
        bound = account_error_bound({"a": F(100), "b": F(-100), "c": F(0)})
        self.assertEqual((bound.up, bound.down, bound.absolute), (10, 10, 10))
        self.assertEqual((bound.up_ids, bound.down_ids), (("a",), ("b",)))
        self.assertEqual(bound.direction, "UP")

    def test_joint_limit_uses_at_most_eight_largest_errors(self):
        errors = {f"id{i:02}": F(i) for i in range(1, 17)}
        bound = account_error_bound(errors)
        self.assertEqual(bound.up_ids, tuple(f"id{i:02}" for i in range(16, 8, -1)))
        self.assertEqual(bound.down, 0)
        self.assertEqual(bound.absolute, F(sum(range(9, 17)), 10))
        ties = account_error_bound({f"id{i:02}": F(100) for i in range(16)})
        self.assertEqual(ties.up_ids, tuple(f"id{i:02}" for i in range(8)))

    def test_nearest_rank_strict_exceedance_and_outward_rounding(self):
        result = distribution(list(map(F, (-102, 0, 100, 101))))
        self.assertEqual((result["p50_bp"], result["p95_bp"], result["above100"], result["above100_share"]),
                         (100, 102, 2, F(1, 2)))
        self.assertEqual(result["mean_signed_bp"], F(99, 4))
        self.assertTrue(all(value is None for value in distribution([]).values()))
        self.assertEqual(decimal(F(1, 3), upward=True), "0.333334")
        self.assertEqual(decimal(F(1, 3)), "0.333333")
        self.assertEqual(decimal(F(-1, 8)), "-0.125000")

    def test_incomplete_date_has_no_bound_even_with_known_truth(self):
        rows = [Sample(("2021", "2021-01-29", "2021-02-05", f"SYN_{i:02}"), i + 1,
                       "CONDITIONAL", "OK", 0, 100, estimate_prior([100] * 5), 0) for i in range(16)]
        omitting = replace(rows[0], prior=estimate_prior([100, None, 100, 100, 100]))
        known_truth, bounds = date_bounds([omitting, *rows[1:]])
        self.assertEqual(known_truth[0]["reason"], "HISTORY_MISSING")
        self.assertEqual(bounds, [])
        absent_truth = replace(omitting, truth_cents=None, status="UNKNOWN")
        both, bounds = date_bounds([absent_truth, *rows[1:]])
        self.assertEqual(both[0]["reason"], "TRUTH_AND_HISTORY_MISSING")
        self.assertEqual(bounds, [])
        _, full = date_bounds(rows)
        self.assertEqual([row.witness.absolute for row in full], [0, 0, 0])

    def test_duplicate_projection_key_stops(self):
        key = ("2021", "s", "d", "SYN_A")
        with self.assertRaises(InputError) as fail:
            indexed([{"key": key}, {"key": key}], lambda row: row["key"], "вымышленной проекции")
        self.assertIn("SYN_A", fail.exception.issue["key"])


class ArchivedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.samples = read_samples(ROOT)
        cls.masks = mask_errors(cls.samples)
        cls.errors, cls.deltas = metrics(cls.masks)
        cls.coverage, cls.bounds = date_bounds(cls.samples)

    def test_masks_cohorts_and_baseline_metrics(self):
        self.assertEqual(len(self.samples), 18_085)
        self.assertEqual(len(self.masks), 17_677)
        self.assertEqual(sum(mask.row.event_rows > 0 for mask in self.masks), 246)
        self.assertEqual(check_baseline(ROOT, self.errors), 18)
        common = {(row["year"], row["sample"], row["method"]): row for row in self.errors if row["comparison"] == "ALL3"}
        self.assertEqual(common["BOTH", "ALL", "MED5"]["common"], 14_214)
        self.assertEqual(common["BOTH", "EVENT", "MED5"]["common"], 187)
        self.assertEqual(common["BOTH", "NO_EVENT", "MED5"]["common"], 14_027)
        self.assertEqual(decimal(common["BOTH", "ALL", "MED5"]["mae_bp"]), "117.584999")
        by_key = {(row["year"], row["sample"], row["reference"]): row for row in self.deltas}
        self.assertLess(by_key["2019", "EVENT", "MEAN5"]["mean_delta_abs_bp"], 0)
        self.assertGreater(by_key["BOTH", "EVENT", "MEAN5"]["mean_delta_abs_bp"], 0)
        self.assertTrue(all(row["wins"] + row["ties"] + row["losses"] == row["common"] for row in self.deltas))

    def test_actual_gap_diagnostics_and_individual_mask_nav(self):
        gaps = gap_rows(self.samples)
        self.assertEqual(len(gaps), 408)
        self.assertEqual(sum(row["med5_cents"] is not None for row in gaps), 34)
        focus = [row for row in gaps if row["focus"]]
        self.assertEqual(len(focus), 20)
        self.assertEqual(sum(row["med5_cents"] is not None for row in focus), 18)
        self.assertTrue(all(row["reference_status"] == "UNKNOWN" for row in gaps))
        key = ("2021", "2021-02-26", "2021-03-26", "CUSIP.071813109")
        masked = next(mask for mask in self.masks if mask.row.key == key)
        row = mask_rows([masked])[0]
        self.assertEqual((row["true_cents"], row["prev_cents"], row["mean5_cents"], row["med5_cents"]),
                         (8595, 8341, F(40863, 5), 8160))
        difference = F(181 * 10_000, 8595)
        self.assertEqual(row["med5_minus_prev_abs_bp"], difference)
        self.assertEqual(row["med5_minus_prev_abs_account_bp"], difference / 10)

    def test_joint_coverage_and_exact_attainment(self):
        self.assertEqual(len(self.coverage), 504)
        self.assertEqual(len(self.bounds), 1020)
        self.assertEqual(Counter(row["reason"] for row in self.coverage),
                         {"OK": 340, "HISTORY_MISSING": 148, "TRUTH_MISSING": 13, "TRUTH_AND_HISTORY_MISSING": 3})
        day = ("2021", "2021-02-26", "2021-03-26")
        peak = max((row for row in self.bounds if row.method == "MED5"), key=lambda row: row.witness.absolute)
        self.assertEqual(peak.session, day)
        self.assertEqual(peak.witness.direction, "DOWN")
        self.assertEqual(len(peak.witness.down_ids) * ISSUE_CAP, F(4, 5))
        active = {mask.row.key[-1]: mask for mask in self.masks if mask.row.key[:3] == day and mask.row.ordinal is not None}
        errors = [-active[sid].errors["MED5"] for sid in peak.witness.down_ids]
        self.assertEqual(sum(errors) / 10, peak.witness.absolute)
        self.assertEqual(decimal(peak.witness.absolute, upward=True), "319.037365")
        summary = date_summary(self.coverage, self.bounds)
        self.assertEqual([summary[y]["covered_dates"] for y in ("2019", "2021")], [166, 174])

    def test_month_boundary_uses_old_window_before_new_signal(self):
        grid = session_history(ROOT)
        self.assertIn(("2021", "2021-07-30", "2021-08-31"), grid)
        self.assertNotIn(("2021", "2021-08-31", "2021-08-31"), grid)
        self.assertEqual(grid["2021", "2021-08-31", "2021-09-01"], ("2021-08-31",))


if __name__ == "__main__":
    unittest.main()
