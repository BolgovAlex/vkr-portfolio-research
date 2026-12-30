import csv
import gzip
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from math import fsum
from pathlib import Path
from zoneinfo import ZoneInfo

from dispersion import score
from inputs import _known_value, read_forecasts, read_members, read_outcomes
from run import BASE, calculation, write_result
from study import delete_blocks, loss_parts


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]


class DispersionTest(unittest.TestCase):
    def test_pair_order_and_missing_outcomes(self):
        forecasts = [0.1, 0.2, 0.3, 0.4, 0.5, 0.75]
        result = score(forecasts, [0.0, None, 0.5, -0.5])
        self.assertEqual(result[0], 3)
        self.assertAlmostEqual(result[1], 0.1925)
        self.assertEqual(result[2:], (1.25, 2.0))

    def test_zero_pairs_and_zero_outcomes(self):
        empty = score([0.3], [0.0, None])
        self.assertEqual(empty, (0, 0.0, 0.0, 0.0))
        self.assertIs(type(empty[0]), int)
        self.assertTrue(all(type(v) is float for v in empty[1:]))
        self.assertEqual(score([0.0], [0.0, 0.0]), (1, 0.0, 0.0, 0.0))

    def test_common_shift_can_reverse_both_directions(self):
        scenario = [-0.125, -0.0625]
        actual = [v + 0.1875 for v in scenario]
        pred = abs(scenario[0] - scenario[1])
        self.assertTrue(all(v < 0 for v in scenario))
        self.assertTrue(all(v > 0 for v in actual))
        self.assertEqual(score([pred], actual), (1, 0.0, pred, pred))

    def test_shape_and_invalid_values(self):
        for forecasts, values in (
            ([], [0.0, 0.0]), ([0.0, 0.1], [0.0, 0.0]), ([0.0], [0.0]),
            ([0.0], [0.0] * 17), ((0.0,), [0.0, 0.0]), ([0.0], (0.0, 0.0)),
            ([0.0], [True, 0.0]), ([0.0], [0.0, float("inf")]),
            ([-0.1], [0.0, None]), ([None], [0.0, 0.0]), ([float("nan")], [None, None]),
            ([1e308], [0.0, 0.0]),
        ):
            with self.subTest(forecasts=forecasts, values=values), self.assertRaises(ValueError):
                score(forecasts, values)

    def test_pair_decomposition_against_direct_squares(self):
        for p, q, actual in ((0.125, 0.25, 0.0), (0.125, 0.25, 0.5), (0.25, 0.25, 0.75)):
            with self.subTest(p=p, q=q, actual=actual):
                difference, square, cross = loss_parts(p, q, actual)
                self.assertEqual(difference, (p - actual) ** 2 - (q - actual) ** 2)
                self.assertEqual(difference, square + cross)


class ExclusionTest(unittest.TestCase):
    @staticmethod
    def row(end, year, n, delta):
        return dict(group="FIRST", outcome_end=end, outcome_year=year, known_pairs=n, delta_sse=delta)

    def test_year_grouped_by_end_and_uses_retained_pairs_as_divisor(self):
        rows = [
            self.row("2020-01-31", 2020, 2, -0.3),
            self.row("2020-02-28", 2020, 8, -0.3),
            self.row("2021-01-29", 2021, 7, 0.1),
        ]
        days = delete_blocks(rows, "date")
        self.assertTrue(all(r["remaining_sign"] == "NEGATIVE" for r in days))
        first = delete_blocks(rows, "outcome_year")[0]
        self.assertEqual(first["omitted_signals"], 2)
        self.assertEqual(first["remaining_known_pairs"], 7)
        self.assertEqual(first["remaining_delta_mse"], 0.1 / 7)
        self.assertTrue(first["sign_changed"])

    def test_empty_remainder_and_exact_zero_are_distinct(self):
        singleton = delete_blocks([self.row("2020-01-31", 2020, 1, -0.5)], "date")[0]
        self.assertEqual(singleton["remaining_sign"], "UNKNOWN")
        self.assertIsNone(singleton["remaining_delta_mse"])
        self.assertIsNone(singleton["sign_changed"])
        rows = [self.row("2020-01-31", 2020, 1, -0.5), self.row("2020-02-28", 2020, 1, 0.0)]
        equal = delete_blocks(rows, "date")[0]
        self.assertEqual(equal["remaining_sign"], "ZERO")
        self.assertTrue(equal["sign_changed"])


class AdmissionTest(unittest.TestCase):
    def test_known_value_time_after_new_york_close(self):
        ny = ZoneInfo("America/New_York")
        end = date(2020, 7, 31)
        row = dict(source="observed_archive_proxy", end="2020-07-31", available="2020-07-31T20:00:01+00:00", value="0")
        self.assertEqual(_known_value(row, end, "TEST", ny), 0.0)
        for changed in (
            {"available": "2020-07-31T20:00:00+00:00"}, {"available": "2020-07-31T20:00:01"},
            {"available": "2022-01-01T00:00:00+00:00"}, {"end": "2020-08-03"},
            {"value": "NaN"}, {"source": "missing_endpoint_quote"},
        ):
            with self.subTest(changed=changed), self.assertRaisesRegex(ValueError, "STOP"):
                _known_value(dict(row, **changed), end, "TEST", ny)

    def test_duplicate_and_missing_forecast_pairs(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "spread.csv.gz"
            for count, state in ((1, "UNKNOWN"), (2, "STOP")):
                with gzip.open(path, "wt", encoding="utf-8", newline="") as stream:
                    writer = csv.writer(stream)
                    writer.writerow(("t", "group", "i", "j", "SYNC", "SHIFT", "SORT", "IND"))
                    writer.writerows([(425, "FIRST", 0, 1, 0, 0, 0, 0)] * count)
                with self.subTest(count=count), self.assertRaisesRegex(ValueError, state):
                    read_forecasts(path, {(425, "FIRST"): tuple(range(16))})

    def test_missing_and_changed_manifest_emit_status(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            output = root / "output"
            self.assertEqual(write_result(root, output), "UNKNOWN")
            (root / BASE).mkdir(parents=True)
            (root / BASE / "sol_1.sha256").write_text("invalid\n", encoding="utf-8")
            self.assertEqual(write_result(root, output), "STOP")
            summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["scope"]["annual_risk"], "UNKNOWN")
            self.assertFalse((output / "scores.csv").exists())

    def test_library_and_modules_import_by_path(self):
        code = """
import importlib.util
import pathlib
import sys
before = sys.path[:]
for path in pathlib.Path(sys.argv[1]).glob('*.py'):
    if not path.name.startswith('test_'):
        spec = importlib.util.spec_from_file_location('r112_test_' + path.stem, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
assert sys.path == before
"""
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-c", code, str(HERE)],
            text=True, capture_output=True, check=True,
        )
        self.assertEqual(result.stdout, "")


class ArchiveTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        (cls.scores, cls.comparisons, cls.largest, cls.stability), cls.summary = calculation(ROOT)

    def test_counts_and_common_known_support(self):
        self.assertEqual([len(x) for x in (self.scores, self.comparisons, self.largest, self.stability)],
                         [1400, 1050, 60, 380])
        self.assertEqual(self.summary["states"], {"KNOWN": 5575, "STATUS": 16})
        self.assertEqual(self.summary["last_outcome"], "2021-12-31")
        for n in range(0, len(self.scores), 4):
            block = self.scores[n:n + 4]
            self.assertEqual(len({(r["known_pairs"], r["actual_sum"]) for r in block}), 1)
            self.assertEqual(block[0]["known_pairs"] + block[0]["unknown_pairs"], 120)
        groups = self.summary["groups"]
        self.assertEqual(groups["FIRST"]["modes"]["SYNC"]["known_pairs"], 20866)
        self.assertEqual(groups["LAST"]["modes"]["SYNC"]["known_pairs"], 20896)

    def test_decomposition_and_aggregate_against_direct_scores(self):
        self.assertLess(self.summary["max_decomposition_residual"], 1e-14)
        self.assertLess(self.summary["max_direct_residual"], 1e-14)
        for data in self.summary["groups"].values():
            sync = data["modes"]["SYNC"]
            for mode in ("IND", "SHIFT", "SORT"):
                values = data["controls"][mode]
                self.assertLess(values["delta_mse"], 0.0)
                self.assertAlmostEqual(values["delta_mse"], sync["mse"] - data["modes"][mode]["mse"], delta=1e-14)
                self.assertAlmostEqual(
                    values["delta_sse"], fsum((values["forecast_square_sse"], values["cross_sse"])), delta=1e-12
                )

    def test_leave_out_signs_and_calendar_year(self):
        first, last = (self.summary["groups"][group]["stability"] for group in ("FIRST", "LAST"))
        for data in (first, last):
            self.assertEqual(data["date"]["sign_counts"], {"NEGATIVE": 175})
        self.assertEqual([r["omitted"] for r in first["outcome_year"]["changes"]], [2010, 2012, 2013])
        self.assertEqual(last["outcome_year"]["sign_counts"], {"NEGATIVE": 15})
        self.assertEqual(first["outcome_year"]["changes"][0]["remaining_known_pairs"], 19426)

    def test_largest_pair_independently_on_its_two_outcomes(self):
        top = self.summary["groups"]["FIRST"]["controls"]["IND"]["largest"]["pair"][0]
        base = ROOT / BASE
        members, signals = read_members(base / "frame/thresholds.csv.gz")
        outcomes, _ = read_outcomes(base / "shared/outcomes.csv", members, signals)
        x, y = (Decimal.from_float(outcomes[top["t"], top[k]]["value"]) for k in ("key_i", "key_j"))
        p, q = (Decimal.from_float(top[k]) for k in ("pred_sync", "pred_other"))
        direct = (p - abs(x - y)) ** 2 - (q - abs(x - y)) ** 2
        self.assertAlmostEqual(top["delta_sse"], float(direct), delta=1e-14)
        denominator = self.summary["groups"]["FIRST"]["controls"]["IND"]["absolute_pair_sse"]
        self.assertAlmostEqual(top["unit_abs_share"], abs(top["delta_sse"]) / denominator)


if __name__ == "__main__":
    unittest.main()
