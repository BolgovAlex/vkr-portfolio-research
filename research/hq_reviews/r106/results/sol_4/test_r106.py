import csv
import importlib.util
import inspect
import json
import tempfile
import unittest
from pathlib import Path

from coverage import repair_bounds
from report import aggregate, history_parts, monthly_rows, priorities, windows, yearly
from run import R106, run

ROOT = next(parent for parent in Path(__file__).resolve().parents if (parent / R106).is_dir())


def input_rows():
    with (ROOT / R106 / "shared/coverage.csv").open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


class RepairBoundsTests(unittest.TestCase):
    def test_importlib_public_arithmetic_no_files(self):
        path = Path(__file__).with_name("coverage.py")
        spec = importlib.util.spec_from_file_location("r106_external_coverage", path)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertEqual(list(inspect.signature(mod.repair_bounds).parameters), [
            "days", "p", "x60", "one_gap", "many_gaps", "gap_sessions", "tail_min", "tail_sum",
        ])
        self.assertEqual(mod.repair_bounds(253, 4, 4, 0, 0, 0, 253, 1012)["recover_le5_upper"], 0)

    def test_empty_and_only_single_gaps(self):
        empty = repair_bounds(260, 0, 0, 0, 0, 0, None, 0)
        self.assertEqual(empty["recover_1"], 0)
        self.assertEqual(empty["recover_le2_upper"], 0)
        two = repair_bounds(260, 3, 1, 2, 0, 2, 258, 777)
        self.assertEqual(two["max_gaps_from_tail"], 2)
        self.assertEqual(two["required_max_gaps_from_tail_sum"], 1)
        self.assertEqual((two["recover_1"], two["recover_le2_lower"], two["recover_le5_upper"]), (2, 2, 2))

    def test_bounds_attained_by_constructive_distributions(self):
        result = repair_bounds(260, 4, 1, 1, 2, 10, 253, 1026)
        self.assertEqual(result["max_gaps_from_tail"], 7)
        self.assertEqual(result["required_max_gaps_from_tail_sum"], 3)
        self.assertEqual((result["recover_le2_lower"], result["recover_le2_upper"]), (1, 2))
        self.assertEqual((result["recover_le5_lower"], result["recover_le5_upper"]), (2, 3))
        witnesses = (
            ((0, 1, 2, 7), (0, 5, 2, 7)),
            ((0, 1, 4, 5), (0, 3, 4, 7)),
        )
        for gaps, deficits in witnesses:
            self.assertEqual(sum(gaps), 10)
            self.assertEqual(sum(260 - value for value in deficits), 1026)
            self.assertEqual(min(260 - value for value in deficits), 253)
            self.assertTrue(all(gap <= deficit for gap, deficit in zip(gaps, deficits, strict=True)))
        self.assertEqual([sum(0 < value <= 2 for value in gaps) for gaps, _ in witnesses], [2, 1])
        self.assertEqual([sum(0 < value <= 5 for value in gaps) for gaps, _ in witnesses], [2, 3])

    def test_tail_sum_forces_large_gap_even_when_total_alone_would_allow_none(self):
        result = repair_bounds(260, 4, 1, 1, 2, 9, 253, 1030)
        self.assertEqual(result["required_max_gaps_from_tail_sum"], 6)
        self.assertEqual((result["recover_le5_lower"], result["recover_le5_upper"]), (2, 2))
        self.assertEqual((result["recover_exact2_lower"], result["recover_exact2_upper"]), (1, 1))
        self.assertEqual(result["recover_exact5_outer_upper"], 0)

    def test_budget_above_maximum_and_zero_large_gaps(self):
        result = repair_bounds(258, 4, 1, 1, 2, 8, 253, 1024)
        self.assertEqual(result["max_gaps_from_tail"], 5)
        self.assertEqual((result["recover_le5_lower"], result["recover_le5_upper"]), (3, 3))
        self.assertEqual(result["recover_le2_upper"], 2)
        case = repair_bounds(260, 4, 1, 1, 2, 7, 253, 1030)
        self.assertEqual(case["required_max_gaps_from_tail_sum"], 4)
        self.assertEqual((case["recover_le5_lower"], case["recover_le5_upper"]), (3, 3))

    def test_invalid_inputs_and_unsupported_aggregate_stop(self):
        for args in (
            (260, 4, 1, 1, 2, 9, 253, 1031),  # нужен ряд с семью пропусками, невозможный при сумме
            (260, 4, 1, 1, 2, 9, 252, 1030),  # меньше 253 известных в P
            (260, 4, 2, 1, 2, 9, 253, 1030),  # неполная или пересекающаяся разбивка
            (260, True, 1, 1, 2, 9, 253, 1030),
        ):
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, "^STOP"):
                repair_bounds(*args)
        with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
            repair_bounds(260, 4, 1, 1, 2, 9, None, 1030)


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.raw = input_rows()
        self.rows = monthly_rows(self.raw)

    def test_calendar_h60_unknown_and_observed_zero_separate(self):
        self.assertEqual(len(self.rows), 600)
        self.assertIsNone(self.rows[0]["h60"])
        self.assertEqual(self.rows[0]["x60"], 0)
        self.assertEqual(self.rows[37]["h60_comparison_status"], "UNKNOWN")
        self.assertEqual(self.rows[38]["return_month"], "1975-03")
        self.assertEqual(self.rows[38]["h60_comparison_status"], "KNOWN")
        self.assertEqual(self.rows[-1]["signal"], "2021-11-30")
        self.assertEqual(self.rows[-1]["return_month"], "2021-12")

    def test_pairs_weight_mean_lengths_and_gap_counts(self):
        result = aggregate(self.rows[-300:])
        self.assertEqual(result["mean_missing_per_incomplete_exact"], "5530588/11115")
        self.assertEqual(result["mean_tail_per_incomplete_exact"], "3738734/3705")
        self.assertEqual(result["p_without_continuous"], 35283)
        self.assertEqual(result["incomplete_with_continuous"], 711)
        self.assertEqual(result["incomplete_without_continuous"], 10404)
        self.assertEqual(result["extra_one_source"], 17293)

    def test_windows_and_full_calendar_mask(self):
        result = windows(self.rows)
        whole, full = result[::2], result[1::2]
        self.assertEqual([r["months"] for r in whole], [300, 420, 480, 600])
        self.assertEqual([r["months"] for r in full], [300, 311, 311, 311])
        self.assertEqual([r["recover_1"] for r in whole], [487, 1537, 3814, 6444])
        self.assertEqual([r["recover_le2_upper"] for r in whole], [6454, 8770, 12311, 27356])
        self.assertEqual([r["recover_le5_upper"] for r in whole], [6469, 8785, 12329, 27403])
        self.assertEqual([r["min_x60_after_recover_1"] for r in whole], [348, 348, 348, 0])
        self.assertEqual([r["months_h60_unknown"] for r in whole], [0, 0, 0, 38])

    def test_dates_bad_mask_and_group_totals_rejected(self):
        with self.assertRaisesRegex(ValueError, "^STOP неверная ось"):
            monthly_rows(self.raw[1:])
        replayed = [*self.raw[:39], self.raw[38], *self.raw[40:]]
        with self.assertRaisesRegex(ValueError, "^STOP неверная ось"):
            monthly_rows(replayed)
        wrong_mask = [*self.raw[:-1], dict(self.raw[-1], mask="0")]
        with self.assertRaisesRegex(ValueError, "^STOP несогласованная полная"):
            monthly_rows(wrong_mask)
        invalid = [dict(self.raw[0], one_gap="2"), *self.raw[1:]]
        with self.assertRaisesRegex(ValueError, "^STOP P не равно"):
            monthly_rows(invalid)

    def test_priorities_know_return_years_and_do_not_mix_first_38(self):
        year = yearly(self.rows)
        self.assertEqual([row["year"] for row in year], [str(1972 + offset) for offset in range(50)])
        self.assertTrue(all(row["months"] == 12 for row in year))
        early = history_parts(self.rows)[0]
        self.assertEqual((early["months"], early["x60"], early["h60"]), (38, 4588, None))
        selected = next(row for row in priorities(self.rows)
                        if row["scope"] == "BASE_25_YEARS" and row["criterion"] == "one_gap")
        self.assertEqual((selected["signal"], selected["one_gap"]), ("2001-01-31", 108))


class PublishedOutputTests(unittest.TestCase):
    def test_public_repeat_outputs_and_limits(self):
        with tempfile.TemporaryDirectory() as temporary:
            out = Path(temporary) / "result"
            run(ROOT, out)
            summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["wide_market_run"], "STOP")
            self.assertEqual(summary["wide_market_status"], "UNKNOWN")
            self.assertEqual(summary["rows_filled_in_archive"], 0)
            self.assertEqual(summary["windows"][0]["recover_le5_lower"], 487)
            self.assertEqual(summary["windows"][0]["recover_le5_upper"], 6469)
            self.assertEqual(summary["windows"][-1]["recover_le5_upper"], 6581)
            with (out / "gaps.csv").open(newline="", encoding="utf-8") as file:
                yearly_rows = list(csv.DictReader(file))
            self.assertEqual(len(yearly_rows), 50)
            self.assertEqual(yearly_rows[0]["h60"], "")
            self.assertEqual(yearly_rows[0]["x60"], "0")
            with (out / "monthly_bounds.csv").open(newline="", encoding="utf-8") as file:
                monthly = list(csv.DictReader(file))
            self.assertEqual(len(monthly), 600)
            self.assertEqual(monthly[-1]["return_month"], "2021-12")
            self.assertTrue(all(int(row["recover_le5_upper"]) <= int(row["incomplete"]) for row in monthly))


if __name__ == "__main__":
    unittest.main()
