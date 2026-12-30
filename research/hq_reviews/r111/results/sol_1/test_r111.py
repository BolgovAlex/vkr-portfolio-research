import csv
import gzip
import json
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal, localcontext
from pathlib import Path

from inputs import COLUMNS, read_calendar, read_matrices, read_members
from moments import dimension, moments
from rolling import common_columns, replace_first
from run import BASE, calculation, write_result
from study import MODES, compare_window, describe, reshape


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]


class MomentsTest(unittest.TestCase):
    def test_population_covariance_with_constant_column(self):
        mean, cov = moments([[1.0, 2.0, 5.0], [2.0, 4.0, 5.0], [3.0, 6.0, 5.0]])
        self.assertEqual(mean, [2.0, 4.0, 5.0])
        self.assertAlmostEqual(cov[0][0], 2 / 3)
        self.assertAlmostEqual(cov[0][1], 4 / 3)
        self.assertAlmostEqual(cov[1][1], 8 / 3)
        self.assertEqual(cov[0][1], cov[1][0])
        self.assertEqual(cov[2], [0.0, 0.0, 0.0])
        self.assertAlmostEqual(dimension(cov), 1.0)
        self.assertAlmostEqual(dimension([[2.0, 0.0], [0.0, 2.0]]), 2.0)

    def test_zero_matrix_single_row_and_no_columns(self):
        self.assertIsNone(dimension(moments([[2.0, -3.0]])[1]))
        self.assertEqual(moments([[0.0], [0.0]]), ([0.0], [[0.0]]))
        self.assertEqual(moments([[], []]), ([], []))
        self.assertIsNone(dimension([]))

    def test_small_variance_on_large_base_and_scale_of_dimension(self):
        mean, cov = moments([[1e16], [1e16 + 2.0]])
        self.assertEqual(mean, [1e16])
        self.assertAlmostEqual(cov[0][0], 1.0)
        for scale in (1e-300, 1.0, 1e300):
            with self.subTest(scale=scale):
                self.assertAlmostEqual(dimension([[4.0 * scale, 0.0], [0.0, scale]]), 25 / 17)
        self.assertEqual(moments([[1e308], [1e308]]), ([1e308], [[0.0]]))

    def test_invalid_shapes_or_values(self):
        for matrix in ([], ([],), [[True]], [[1]], [[float("inf")]], [[float("nan")]], [[1.0], []]):
            with self.subTest(matrix=matrix), self.assertRaises(ValueError):
                moments(matrix)
        for cov in ([[0.0, 0.0]], [[0.0, 1.0], [0.0, 1.0]], [[-1.0]], [[0.0, 1.0], [1.0, 0.0]]):
            with self.subTest(cov=cov), self.assertRaises(ValueError):
                dimension(cov)

    def test_group_row_permutation_preserves_sync_moments(self):
        matrix = [[0.08, -0.07], [0.04, 0.10], [0.06, 0.20], [-0.12, -0.14]]
        permuted = [matrix[i] for i in (2, 0, 3, 1)]
        self.assertEqual(moments(reshape(matrix, "SYNC")), moments(reshape(permuted, "SYNC")))

    def test_modes_repair_rows_without_changing_marginals(self):
        matrix = [[float(i), float(7 - i)] for i in range(8)]
        for mode in MODES:
            with self.subTest(mode=mode):
                altered = reshape(matrix, mode)
                self.assertEqual([sorted(c) for c in zip(*altered)], [sorted(c) for c in zip(*matrix)])
                self.assertEqual(moments(altered)[0], [3.5, 3.5])
        changed = reshape(matrix, "SHIFT")
        for s in range(8):
            self.assertEqual(changed[s], [matrix[s][0], matrix[(s + 7) % 8][1]])
        self.assertAlmostEqual(moments(reshape(matrix, "SORT"))[1][0][1], 5.25)
        self.assertAlmostEqual(moments(matrix)[1][0][1], -5.25)


class WindowTest(unittest.TestCase):
    def setUp(self):
        self.old = [[1.0, 2.0, 10.0], [2.0, 4.0, 20.0], [3.0, 6.0, 30.0]]
        self.new = [[9.0, 4.0, 2.0], [8.0, 6.0, 3.0], [7.0, 10.0, 5.0]]

    def test_remove_enter_and_shift_old_slot(self):
        a, b = ("a", "b", "c"), ("d", "b", "a")
        keys, old_rows, new_rows = common_columns(a, self.old, b, self.new)
        self.assertEqual(keys, ("a", "b"))
        self.assertEqual(old_rows[1:], new_rows[:-1])
        _, covariance, numerators, denominator = replace_first(old_rows, new_rows[-1])
        self.assertEqual(denominator, 9)
        self.assertEqual(numerators, [[14.0, 28.0], [28.0, 56.0]])
        self.assertAlmostEqual(covariance[0][1], 28 / 9)
        out = compare_window(
            61, "FIRST", a, self.old, b, self.new, describe(*moments(self.old)), describe(*moments(self.new))
        )
        self.assertEqual((out["kept"], out["removed"], out["entered"], out["shifted"]), (2, 1, 1, 1))
        self.assertEqual(out["update_status"], "OK")
        self.assertAlmostEqual(out["update_delta"], 0.0)
        self.assertAlmostEqual(out["mean_cov_old_common"], 4 / 3)
        self.assertAlmostEqual(out["mean_cov_new_common"], 28 / 9)
        self.assertAlmostEqual(out["dimension_residual"], 0.0)

    def test_one_common_column_and_disjoint_keys(self):
        old = [[1.0], [2.0], [3.0]]
        new = [[2.0], [3.0], [5.0]]
        args = (describe(*moments(old)), describe(*moments(new)))
        one = compare_window(61, "FIRST", ("a",), old, ("a",), new, *args)
        self.assertEqual(one["update_status"], "OK")
        self.assertEqual(one["dimension_new_common"], 1.0)
        self.assertIsNone(one["cross_change_delta"])
        self.assertIsNone(one["mean_cov_new_common"])
        self.assertAlmostEqual(one["trace_new_common"], 14 / 9)
        disjoint = compare_window(61, "FIRST", ("a",), old, ("b",), new, *args)
        self.assertEqual(disjoint["update_status"], "UNKNOWN")
        self.assertEqual(disjoint["update_reason"], "NO_COMMON_KEYS")
        self.assertIsNone(disjoint["trace_window"])

    def test_revised_value_in_the_overlap_blocks_replace_first(self):
        old = [[1.0], [2.0]]
        new = [[2.5], [3.0]]
        out = compare_window(
            61, "FIRST", ("a",), old, ("a",), new, describe(*moments(old)), describe(*moments(new))
        )
        self.assertEqual(out["update_reason"], "OVERLAP_VALUES_DIFFER")
        self.assertEqual(out["update_status"], "UNKNOWN")
        self.assertIsNone(out["update_denominator"])
        self.assertAlmostEqual(out["change_new"], 0.0625, delta=1e-16)

    def test_update_centering_near_large_base(self):
        matrix = [[1e12, 1e12 + 5.0], [1e12 + 1.0, 1e12], [1e12 + 2.0, 1e12 + 1.0]]
        added = [1e12 + 3.0, 1e12 + 2.0]
        mean, cov, _, _ = replace_first(matrix, added)
        reference_mean, reference_cov = moments(matrix[1:] + [added])
        self.assertEqual(mean, reference_mean)
        for actual, expected in zip(cov, reference_cov, strict=True):
            for value, reference in zip(actual, expected, strict=True):
                self.assertAlmostEqual(value, reference)


class AdmissionTest(unittest.TestCase):
    def test_future_row_rejected_before_price_arithmetic(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "matrix.csv.gz"
            with gzip.open(path, "wt", encoding="utf-8", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(("t", "group", "s", *COLUMNS))
                writer.writerow((100, "FIRST", 39, *([0] * 16)))
                writer.writerow((100, "FIRST", 99, *(["не число"] * 16)))
            with self.assertRaisesRegex(ValueError, "STOP: несовместимый месяц истории"):
                read_matrices(path, {(100, "FIRST"): tuple(COLUMNS)})

    def test_extra_cell_is_not_a_valid_matrix_row(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "matrix.csv.gz"
            with gzip.open(path, "wt", encoding="utf-8", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(("t", "group", "s", *COLUMNS))
                writer.writerow((100, "FIRST", 39, *([0] * 16), 1))
            with self.assertRaisesRegex(ValueError, "STOP: лишние значения"):
                read_matrices(path, {(100, "FIRST"): tuple(COLUMNS)})

    def test_missing_manifest_publishes_unknown(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            output = root / "output"
            self.assertEqual(write_result(root, output), "UNKNOWN")
            receipt = json.loads((output / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(receipt["scope"]["market_run"], "STOP")
            self.assertIn("sol_1.sha256", receipt["reason"])
            self.assertFalse((output / "moments.csv").exists())

    def test_modules_imported_by_path_without_running(self):
        code = """
import importlib.util
import pathlib
import sys
before = sys.path[:]
for path in pathlib.Path(sys.argv[1]).glob('*.py'):
    if not path.name.startswith('test_'):
        spec = importlib.util.spec_from_file_location('r111_test_' + path.stem, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
assert sys.path == before
"""
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-c", code, str(HERE)],
            capture_output=True, check=True, text=True,
        )
        self.assertEqual(result.stdout, "")


class ArchiveTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.modes, cls.windows, cls.receipt = calculation(ROOT)

    def test_coverage_modes_and_sample_comparison(self):
        self.assertEqual(len(self.modes), 1050)
        self.assertEqual(len(self.windows), 348)
        self.assertEqual(self.receipt["date_count"], 175)
        self.assertEqual(self.receipt["calendar_status"], {"NO_PANEL": 37, "WARMUP": 61, "THIN": 27, "READY": 175})
        self.assertEqual(len(self.receipt["full_calendar_years_with_input"]), 14)
        for data in self.receipt["modes"].values():
            self.assertEqual(data["paired_dimension"]["SHIFT"]["increased"], 175)
            self.assertEqual(data["paired_dimension"]["SORT"]["decreased"], 175)
        self.assertLessEqual(self.receipt["max_mean_drift"], 1e-16)
        self.assertLessEqual(self.receipt["max_variance_drift"], 1e-16)

    def test_all_rolling_updates_match_direct(self):
        self.assertTrue(all(row["update_status"] == "OK" for row in self.windows))
        self.assertTrue(all(row["update_denominator"] == 3600 for row in self.windows))
        self.assertLess(abs(self.receipt["worst_update"]["update_delta"]), 1e-15)
        self.assertTrue(all(abs(row["dimension_residual"]) < 1e-13 for row in self.windows))
        self.assertAlmostEqual(self.receipt["worst_covariance_move"]["cross_change_delta"], 0.01255294097317464)

    def test_worst_covariance_with_decimal_on_original_columns(self):
        base = ROOT / BASE
        members = read_members(base / "frame/members.csv", read_calendar(base / "frame/calendar.csv"))
        matrices = read_matrices(base / "shared/matrix.csv.gz", members)
        for case, prefix in (("worst_covariance_move", "cross_change_"), ("worst_update", "update_")):
            with self.subTest(case=case):
                item = self.receipt[case]
                index = item["next_t"], item["group"]
                i = members[index].index(item[prefix + "key_i"])
                j = members[index].index(item[prefix + "key_j"])
                with localcontext() as context:
                    context.prec = 70
                    x = [Decimal.from_float(r[i]) for r in matrices[index]]
                    y = [Decimal.from_float(r[j]) for r in matrices[index]]
                    n = Decimal(len(x))
                    numerator = n * sum(a * b for a, b in zip(x, y, strict=True)) - sum(x) * sum(y)
                    expected = float(numerator / n ** 2)
                    actual = item[prefix + "numerator"] / item["update_denominator"]
                    self.assertAlmostEqual(actual, expected, delta=2e-16)


if __name__ == "__main__":
    unittest.main()
