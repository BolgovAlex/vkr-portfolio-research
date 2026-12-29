import csv
import importlib.util
import inspect
import json
import tempfile
import unittest
from copy import deepcopy
from fractions import Fraction
from pathlib import Path

from execution import prepare, prepare_one_cent, settle
from lags import lag_statistics, median_tail_examples, read_lag_groups, reconcile_months
from run import R103, R104, read_rows, run
from stress import execute_trials, next_quotes, prepare_trials, tick_decomposition

ROOT = next(parent for parent in Path(__file__).resolve().parents if (parent / R104).is_dir())
MARKS = (1000, 2000)


def load_file(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ExecutionTests(unittest.TestCase):
    def test_importlib_public_signatures_and_types(self):
        module = load_file("r104_external_contract", Path(__file__).with_name("execution.py"))
        self.assertEqual(list(inspect.signature(module.prepare).parameters), ["old", "target", "cash", "marks"])
        self.assertEqual(list(inspect.signature(module.settle).parameters), ["package", "prices"])
        package = module.prepare((0, 0), (0, 0), 0, MARKS)
        self.assertEqual(package, {"submitted": (0, 0), "limits": (0, 0), "reserve": 0})
        result = module.settle(package, (None, None))
        self.assertEqual(result, {"filled": (0, 0), "paid": 0, "sale": 0, "fee": 0})
        for vector in (package["submitted"], package["limits"], result["filled"]):
            self.assertIs(type(vector), tuple)
            self.assertTrue(all(type(value) is int for value in vector))

    def test_exact_tick_thresholds_and_integer_touch(self):
        for mark, distance in ((1, 0), (999, 0), (1000, 1), (1999, 1), (2000, 2), (2999, 2), (3000, 3)):
            order = prepare((0, 1), (1, 0), 100_000_000, (mark, mark))
            self.assertEqual(order["limits"], (mark + distance, mark - distance))
            self.assertEqual(settle(order, order["limits"])["filled"], (1, -1))
            self.assertEqual(settle(order, (mark + distance + 1, mark - distance))["filled"], (0, -1))
        order = prepare((0, 1), (1, 0), 100_000_000, (1999, 1000))
        self.assertEqual(settle(order, (2001, 998))["filled"], (0, 0))
        self.assertEqual(prepare_one_cent((0, 1), (1, 0), 100_000_000, (999, 2000))["limits"], (1000, 1999))

    def test_reserve_and_fee_units_at_exact_cash(self):
        package = prepare((0, 2), (1, 0), 10_013_003, MARKS)
        self.assertEqual(package, {"submitted": (1, -2), "limits": (1001, 1998), "reserve": 10_013_003})
        self.assertEqual(settle(package, (1001, 1998)), {
            "filled": (1, -2), "paid": 10_013_003, "sale": 39_948_012, "fee": 14_991,
        })
        result = settle(package, (999, 2000))
        self.assertEqual(result["paid"], 9_992_997)
        self.assertEqual(result["sale"], 39_988_000)
        self.assertEqual(result["fee"], 14_997)
        self.assertLessEqual(result["paid"], package["reserve"])

    def test_a_then_b_and_no_reassignment_after_price_refusal(self):
        exact = prepare((0, 0), (1, 1), 30_039_009, MARKS)
        short = prepare((0, 0), (1, 1), 30_039_008, MARKS)
        self.assertEqual(exact, {"submitted": (1, 1), "limits": (1001, 2002), "reserve": 30_039_009})
        self.assertEqual(short, {"submitted": (1, 0), "limits": (1001, 0), "reserve": 10_013_003})
        saved = deepcopy(short)
        self.assertEqual(settle(short, (1002, 2000)), {"filled": (0, 0), "paid": 0, "sale": 0, "fee": 0})
        self.assertEqual(settle(short, (998, 1998))["filled"], (1, 0))
        self.assertEqual(short, saved)
        self.assertEqual(prepare((0, 0), (2, 1), 30_039_009, MARKS)["submitted"], (2, 0))

    def test_sale_does_not_increase_cash_and_unused_quote_is_optional(self):
        package = prepare((0, 1), (1, 0), 0, MARKS)
        self.assertEqual(package, {"submitted": (0, -1), "limits": (0, 1998), "reserve": 0})
        self.assertEqual(settle(package, (None, 2000)), {
            "filled": (0, -1), "paid": 0, "sale": 19_994_000, "fee": 6000,
        })
        buy_only = prepare((0, 2), (1, 2), 10_013_003, MARKS)
        self.assertEqual(settle(buy_only, (1001, None))["filled"], (1, 0))

    def test_missing_submitted_quote_preserves_package(self):
        package = prepare((0, 1), (1, 0), 10_013_003, MARKS)
        saved = deepcopy(package)
        with self.assertRaisesRegex(ValueError, r"^UNKNOWN prices\[A\]"):
            settle(package, (None, 2000))
        with self.assertRaisesRegex(ValueError, r"^UNKNOWN prices\[B\]"):
            settle(package, (1000, None))
        self.assertEqual(package, saved)
        self.assertEqual(settle(package, MARKS)["filled"], (1, -1))

    def test_malformed_input_and_inconsistent_package_stop(self):
        valid = prepare((0, 0), (1, 0), 100_000_000, MARKS)
        for prices in ((0, 2000), (-1, 2000), (True, 2000), [1000, 2000], (1000,)):
            with self.subTest(prices=prices), self.assertRaisesRegex(ValueError, "^STOP"):
                settle(valid, prices)
        for package in (
            dict(valid, reserve=1), dict(valid, fee=0), dict(valid, limits=(1001, 2000)),
            dict(valid, limits=(0, 0)), dict(valid, submitted=(True, 0)),
        ):
            with self.subTest(package=package), self.assertRaisesRegex(ValueError, "^STOP"):
                settle(package, MARKS)
        with self.assertRaisesRegex(ValueError, "^UNKNOWN marks"):
            prepare((0, 0), (1, 0), 10_013_003, (1000, None))
        with self.assertRaisesRegex(ValueError, "^STOP target"):
            prepare((0, 0), (1, False), 10_013_003, MARKS)
        with self.assertRaisesRegex(ValueError, "^STOP cash"):
            prepare((0, 0), (1, 0), True, MARKS)


class TrialTests(unittest.TestCase):
    def test_two_tick_ranges_cancel_in_paired_decomposition(self):
        plans = prepare_trials("MOVING", [{"month": "1997-01", "mark_a": "999", "mark_b": "2000"}])
        trials = execute_trials(plans, {"1997-01": (1000, 2002)})
        self.assertEqual(len(trials), 8)
        self.assertEqual(sum(row["offered_move_cents"] > 0 for row in trials), 4)
        counts = tick_decomposition(trials)
        self.assertEqual([row["paired_submissions"] for row in counts], [2, 2])
        self.assertEqual([row["miss_difference_10bp_minus_1cent"] for row in counts], [1, -1])
        self.assertEqual([row["share_difference_on_mode_submission_base"] for row in counts], ["1/4", "-1/4"])

    def test_future_changes_leave_packages_and_labels_of_inactive_side_intact(self):
        plans = prepare_trials("MOVING", [{"month": "1997-01", "mark_a": "999", "mark_b": "2000"}])
        before = deepcopy(plans)
        known = execute_trials(plans, {"1997-01": (1000, 2002)})
        missing = execute_trials(plans, {"1997-01": (None, 2002)})
        self.assertEqual(plans, before)
        self.assertEqual([row["submitted"] for row in known], [row["submitted"] for row in missing])
        self.assertEqual([row["reserve_micro"] for row in known], [row["reserve_micro"] for row in missing])
        self.assertEqual(sum(row["status"] == "UNKNOWN" for row in missing), 4)
        self.assertTrue(all(row["filled"] is None for row in missing if row["status"] == "UNKNOWN"))

    def test_flat_10bp_matches_r103_on_all_1200_submissions(self):
        module = load_file("r103_execution_control", ROOT / R103 / "results/sol_4/execution.py")
        signals = read_rows(ROOT / R103 / "shared/test_signal.csv")
        quotes = next_quotes(read_rows(ROOT / R103 / "shared/test_later.csv"))
        plans = [trial for trial in prepare_trials("FLAT", signals) if trial.band == "10_BP"]
        self.assertEqual(len(plans), 1200)
        for plan in plans:
            one = (int(plan.column == 0), int(plan.column == 1))
            old, target = ((0, 0), one) if plan.direction == 1 else (one, (0, 0))
            before = module.fill(old, target, 100_000_000_000, quotes[plan.month])
            after = settle(plan.package, quotes[plan.month])
            self.assertEqual(plan.package["submitted"], before["submitted"])
            self.assertEqual(plan.package["reserve"], before["reserve"])
            self.assertEqual(after, {field: before[field] for field in ("filled", "paid", "sale", "fee")})


class LagTests(unittest.TestCase):
    def setUp(self):
        self.raw_groups = read_rows(ROOT / R104 / "reference/lags.csv")
        self.raw_months = read_rows(ROOT / R104 / "shared/gaps.csv")
        self.groups = read_lag_groups(self.raw_groups)

    def test_totals_and_exact_mean_and_median_bounds(self):
        total = reconcile_months(self.raw_months, self.groups)
        self.assertEqual((total["h60"], total["missing"], total["missing_months"]), (113429, 284, 169))
        self.assertEqual((total["exit_missing"], total["next_missing"], total["no_later"]), (277, 55, 55))
        cover, lags, _ = lag_statistics(self.groups)
        self.assertEqual([row["with_last_mark_no_older_than_limit"] for row in cover],
                         [15, 64, 110, 10, 57, 103, 5, 7, 7])
        self.assertEqual([row["outside_limit"] for row in cover if row["max_lag_sessions"] == 10], [174, 174, 0])
        self.assertEqual([row["mean_lag_sessions_exact"] for row in lags], ["905/71", "3609/277", "11/7"])
        self.assertEqual([(row["median_lower_sessions"], row["median_upper_sessions"]) for row in lags],
                         [("11", "19"), ("11", "19"), ("1", "1")])

    def test_tail_witnesses_attain_both_medians_and_preserve_bin_totals(self):
        _, _, bins = lag_statistics(self.groups)
        witnesses = median_tail_examples(bins)
        self.assertEqual(len(witnesses), 2)
        for witness, expected in zip(witnesses, (11, 19), strict=True):
            tail = [row["age_sessions"] for row in witness["tail_sessions_and_counts"] for _ in range(row["count"])]
            self.assertEqual((len(tail), sum(tail)), (174, 3067))
            self.assertTrue(all(age >= 11 for age in tail))
            self.assertEqual(Fraction(tail[31] + tail[32], 2), expected)
            self.assertEqual(tail[35], expected)

    def test_unknown_bucket_duplicate_and_mismatched_month_stop(self):
        with self.assertRaisesRegex(ValueError, "^STOP неизвестная или повторная"):
            read_lag_groups([*self.raw_groups, self.raw_groups[0]])
        with self.assertRaisesRegex(ValueError, "^STOP неполное"):
            read_lag_groups(self.raw_groups[:-1])
        revised = [dict(self.raw_months[0], lag_sum="20"), *self.raw_months[1:]]
        with self.assertRaisesRegex(ValueError, "^STOP месячные и сгруппированные"):
            reconcile_months(revised, self.groups)
        with self.assertRaisesRegex(ValueError, "^STOP несогласованный месяц"):
            reconcile_months(self.raw_months[1:], self.groups)


class PublishedOutputTests(unittest.TestCase):
    def test_pinned_public_repeat_and_shapes(self):
        with tempfile.TemporaryDirectory() as temporary:
            out = Path(temporary) / "result"
            run(ROOT, out)
            summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["wide_market_run"], "STOP")
            self.assertEqual(summary["market_execution_status"], "UNKNOWN")
            self.assertEqual(summary["synthetic"]["isolated_trials"], 4800)
            rows = summary["synthetic"]["all_submissions"]
            self.assertEqual([row["limit_miss_count"] for row in rows], [160, 236, 256, 236])
            self.assertEqual([row["adverse_offer_count"] for row in rows], [439] * 4)
            self.assertEqual([row["fee_bp_on_gross"] for row in rows], ["3"] * 4)
            self.assertEqual([row["miss_difference_10bp_minus_1cent"] for row in summary["synthetic"]["tick_ranges"]],
                             [0, -76, 59, 0, -39])
            with (out / "execution_trials.csv").open(newline="", encoding="utf-8") as file:
                trials = list(csv.DictReader(file))
            self.assertEqual(len(trials), 4800)
            self.assertEqual(sum(row["status"] == "LIMIT_MISS" for row in trials), 888)
            self.assertTrue(all(row["offered_move_pct"] for row in trials))
            examples = json.loads((out / "contract_examples.json").read_text(encoding="utf-8"))
            self.assertEqual([case["status"] for case in examples], ["OK", "OK", "OK", "UNKNOWN", "STOP", "OK"])


if __name__ == "__main__":
    unittest.main()
