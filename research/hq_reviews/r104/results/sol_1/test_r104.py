"""Авторские проверки общего вызова, целых границ и независимых срезов"""

import csv
import inspect
import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from fractions import Fraction
from itertools import product
from math import ceil
from pathlib import Path

from boundaries import intersection, neutral_hold_claim, next_claim, unchanged_price_bands
from markowitz import target
from run import SOURCE
from study import CLAIM, START_OLD, analyze, evaluate, read_signals, shift


HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]


def revalue(nav, old, marks, axis, price):
    updated = list(marks)
    updated[axis] = price
    return nav + old[axis] * (price - marks[axis]) * 10_000, tuple(updated)


class TargetTest(unittest.TestCase):
    def test_import_contract_in_empty_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "markowitz.py"
            shutil.copyfile(HERE / path.name, path)
            script = """
import importlib.util
import sys

spec = importlib.util.spec_from_file_location('r104_markowitz', sys.argv[1])
module = importlib.util.module_from_spec(spec)
before = tuple(sys.path)
spec.loader.exec_module(module)
assert tuple(sys.path) == before
assert module.target(100_000_000_000, (0, 0), 'UN', (1003, 1847)) == (997, 0)
"""
            subprocess.run(
                [sys.executable, "-I", "-B", "-c", script, str(path)],
                cwd=directory, check=True, capture_output=True, text=True,
            )
        self.assertEqual(list(inspect.signature(target).parameters), ["nav", "old", "codes", "marks"])

    def test_codes_and_thresholds_against_rational_weights(self):
        nav = 100_000_000_000
        for marks in ((1000, 2000), (999, 1777), (1500, 2501)):
            for old in ((0, 0), (750, 375), (751, 999), (1000, 500), (1100, 1000)):
                for pair in product("UDN", repeat=2):
                    with self.subTest(marks=marks, old=old, pair=pair):
                        desired = []
                        for q, p, code in zip(old, marks, pair):
                            old_weight = Fraction(q * p * 10_000, nav)
                            weight = {"U": Fraction(1, 10), "D": 0, "N": min(old_weight, Fraction(3, 40))}[code]
                            desired.append(int(weight * nav / (p * 10_000)))
                        self.assertEqual(target(nav, old, "".join(pair), marks), tuple(desired))
        self.assertEqual(target(nav, (750, 375), "NN", (1000, 2000)), (750, 375))
        self.assertEqual(target(nav - 1, (750, 375), "NN", (1000, 2000)), (749, 374))

    def test_missing_and_invalid_fields(self):
        valid = (100_000_000_000, (1000, 0), "UD", (1000, 2000))
        for index in range(4):
            args = list(valid)
            args[index] = None
            with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
                target(*args)
        for args in (
            (valid[0], (1000, None), "UD", valid[3]),
            (valid[0], valid[1], "UD", (1000, None)),
        ):
            with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
                target(*args)
        for index, value in (
            (0, True), (0, 0), (0, 9_999_999_999), (0, 100_000_000_000.0),
            (1, (True, 0)), (1, (-1, 0)), (1, (1000,)), (1, [1000, 0]),
            (2, "UB"), (2, "UNN"), (2, ("U", "D")),
            (3, (1000, True)), (3, (1000, 0)), (3, (1000.0, 2000)), (3, [1000, 2000]),
        ):
            args = list(valid)
            args[index] = value
            with self.subTest(index=index, value=value), self.assertRaisesRegex(ValueError, "^STOP"):
                target(*args)

    def test_half_up_and_neutral_holding_on_neighbors(self):
        self.assertEqual(shift(1500, "BP10", 1), 1502)
        self.assertEqual(shift(1500, "BP10", -1), 1499)
        for claim, edge, expected in ((0, 729, 999), (CLAIM, 733, 998)):
            self.assertEqual(evaluate("ND", (edge, 2000), claim).targets[0], 1000)
            self.assertEqual(evaluate("ND", (edge + 1, 2000), claim).targets[0], expected)
        held = evaluate("ND", (729, 2000))
        self.assertIsNone(next_claim(held.nav, START_OLD, "ND", held.marks, 0))
        self.assertEqual(neutral_hold_claim(held.nav, START_OLD, "ND", held.marks, 0), 0)


class DiagnosticTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.signals = read_signals(REPO / SOURCE)
        cls.result = analyze(cls.signals)
        cls.bases = {row["month"]: row for row in cls.result["baseline"]}

    def check_range(self, nav, old, codes, marks, axis, selected, band):
        low, high = band
        self.assertLessEqual(low, marks[axis])
        if high is not None:
            self.assertGreaterEqual(high, marks[axis])
        checks = [(low, True), (marks[axis], True)]
        if low > 1:
            checks.append((low - 1, False))
        if high is not None:
            checks += [(high, True), (high + 1, False)]
        else:
            checks.append((10 * marks[axis], True))
        base = target(nav, old, codes, marks)
        for price, equal in checks:
            adjusted_nav, updated = revalue(nav, old, marks, axis, price)
            proposal = target(adjusted_nav, old, codes, updated)
            self.assertEqual(
                tuple(proposal[i] for i in selected) == tuple(base[i] for i in selected),
                equal, (codes, marks, axis, price, selected, band),
            )

    def test_synthetic_bands_with_both_holdings_and_zero_residual(self):
        for old, marks, nav in (
            ((137, 89), (91, 122), 274_330_000),
            ((30, 0), (100, 200), 30_000_000),
            ((0, 0), (25, 30), 1),
        ):
            for codes in ("UU", "NU", "UN", "NN", "DD"):
                for axis in (0, 1):
                    own, cross = unchanged_price_bands(nav, old, codes, marks, axis)
                    self.check_range(nav, old, codes, marks, axis, (axis,), own)
                    self.check_range(nav, old, codes, marks, axis, (1 - axis,), cross)
                    self.check_range(nav, old, codes, marks, axis, (0, 1), intersection(own, cross))

    def test_every_published_price_band_and_adjacent_cent(self):
        bands = self.result["price_bounds"]
        self.assertEqual(len(bands), 600)
        self.assertEqual((bands[0]["own_from_cents"], bands[0]["own_through_cents"]), (999, 1000))
        for row in bands:
            base = self.bases[row["month"]]
            marks = (base["mark_a"], base["mark_b"])
            axis = "AB".index(row["moved_asset"])
            for name, selected in (("own", (axis,)), ("cross", (1 - axis,)), ("both", (0, 1))):
                band = (row[f"{name}_from_cents"], row[f"{name}_through_cents"])
                self.check_range(base["nav_micro"], START_OLD, row["h"], marks, axis, selected, band)

    def test_shock_counts_and_nominal_decomposition(self):
        scenarios = self.result["price_summary"]
        self.assertEqual([r["changed"] for r in scenarios], [157, 182, 157, 182, 24, 27, 53, 46])
        self.assertEqual([r["own_changed"] for r in scenarios], [152, 174, 152, 174, 24, 27, 53, 46])
        self.assertEqual([r["cross_changed"] for r in scenarios], [5, 10, 5, 10, 0, 0, 0, 0])
        self.assertEqual([r["gross_delta_micro"] for r in scenarios], [
            -2_083_250_000, 2_409_040_000, -2_083_250_000, 2_409_040_000,
            -56_750_000, -38_850_000, 17_240_000, 89_170_000,
        ])
        self.assertEqual(len(self.result["price_sensitivity"]), 2400)
        for row in self.result["price_sensitivity"]:
            self.assertEqual(row["gross_delta_micro"], row["gross_quantity_effect_micro"] + row["gross_price_effect_micro"])
            self.assertEqual(row["gross_delta_micro"], row["own_gross_delta_micro"] + row["cross_gross_delta_micro"])
            self.assertEqual(
                row["nav_delta_micro"], row["shift_cents"] * (10_000_000 if row["moved_asset"] == "A" else 0)
            )

    def test_exact_claim_thresholds(self):
        rows = self.result["claim_sensitivity"]
        changed = [r for r in rows if r["delta_order_a"] or r["delta_order_b"]]
        self.assertEqual(len(changed), 250)
        self.assertEqual(sum(r["delta_order_a"] != 0 for r in rows), 200)
        self.assertEqual(sum(r["delta_order_b"] != 0 for r in rows), 100)
        self.assertEqual((changed[0]["month"], changed[0]["next_claim_a_exact_micro"]), ("1997-01", 100_000_000))
        neutral = [r for r in rows if r["h"][0] == "N"]
        self.assertEqual((neutral[0]["month"], neutral[0]["next_claim_a_exact_micro"]), ("1997-03", Fraction(80_800_000, 3)))
        self.assertEqual(min(r["neutral_a_hold_exact_micro"] for r in neutral), 10_270_000_000)
        for row in rows:
            base = self.bases[row["month"]]
            marks = (base["mark_a"], base["mark_b"])
            for axis, key in enumerate(("a", "b")):
                exact = row[f"next_claim_{key}_exact_micro"]
                q = base[f"target_{key}"]
                if exact is None:
                    self.assertEqual(evaluate(row["h"], marks, 10**12).targets[axis], q)
                    continue
                self.assertGreater(exact, 0)
                self.assertEqual(ceil(exact), row[f"next_claim_{key}_min_micro"])
                self.assertEqual(evaluate(row["h"], marks, ceil(exact) - 1).targets[axis], q)
                self.assertEqual(evaluate(row["h"], marks, ceil(exact)).targets[axis], q + 1)
            if row["h"][0] == "N":
                edge = ceil(row["neutral_a_hold_exact_micro"])
                self.assertLess(evaluate(row["h"], marks, edge - 1).targets[0], 1000)
                self.assertEqual(evaluate(row["h"], marks, edge).targets[0], 1000)

    def test_signal_reader_uses_only_phase_fields_and_reports_missing_marks(self):
        fields = signal_buffer()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "signal.csv"
            path.write_text(fields.getvalue(), encoding="utf-8")
            self.assertEqual(read_signals(path), self.signals)
            first_mark = f"{self.signals[0].marks[0]},"
            lines = fields.getvalue().splitlines(keepends=True)
            lines[1] = lines[1].replace(first_mark, ",", 1)
            path.write_text("".join(lines), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
                read_signals(path)


def signal_buffer():
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(("month", "mark_a", "mark_b", "h", "b"))
    for s in read_signals(REPO / SOURCE):
        writer.writerow((s.month, *s.marks, s.codes, "вне входа Марковица"))
    return buffer


if __name__ == "__main__":
    unittest.main()
