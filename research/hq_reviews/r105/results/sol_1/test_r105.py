"""Авторские проверки общего вызова, целых лотов и архивных знаменателей"""

import inspect
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from fractions import Fraction
from itertools import product
from pathlib import Path
from unittest.mock import patch

import archive
import static_study
from markowitz import target, weights
from run import FIXTURE, FUNNEL, MANIFEST, load_fixture, run


HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]
NAV = 100_000_000_000
SELECTED = tuple(f"T{i:03}" for i in range(8))
MARKS = dict.fromkeys((*SELECTED, "T599"), 1000)


class ContractTest(unittest.TestCase):
    def test_isolated_import_and_callable_types(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "markowitz.py"
            shutil.copyfile(HERE / path.name, path)
            script = """
import importlib.util
import sys
from fractions import Fraction

spec = importlib.util.spec_from_file_location('r105_markowitz', sys.argv[1])
module = importlib.util.module_from_spec(spec)
before = tuple(sys.path)
spec.loader.exec_module(module)
assert tuple(sys.path) == before
keys = tuple(f'T{i:03}' for i in range(8))
marks = dict.fromkeys(keys, 1234)
assert module.weights(100_000_000_000, {}, marks, keys) == dict.fromkeys(keys, Fraction(17, 200))
assert module.target(100_000_000_000, {}, marks, keys) == dict.fromkeys(keys, 688)
"""
            subprocess.run(
                [sys.executable, "-I", "-B", "-c", script, str(path)],
                cwd=temp, check=True, capture_output=True, text=True,
            )
        for operation in (target, weights):
            self.assertEqual(list(inspect.signature(operation).parameters), ["nav", "old", "marks", "selected"])

    def test_closed_interval_with_exact_equalities(self):
        for old_count, expected in ((849, 850), (850, 850), (875, 875), (900, 900), (901, 900)):
            with self.subTest(old_count=old_count):
                old = {"T000": old_count}
                self.assertEqual(target(NAV, old, MARKS, SELECTED)["T000"], expected)
                self.assertEqual(weights(NAV, old, MARKS, SELECTED)["T000"], Fraction(expected, 10_000))

    def test_integer_lower_holding_below_continuous_floor_and_zero_goals(self):
        marks = MARKS | {"T000": 700}
        for previous, final in ((1213, 1214), (1214, 1214), (1285, 1285), (1286, 1285)):
            self.assertEqual(target(NAV, {"T000": previous}, marks, SELECTED)["T000"], final)
        self.assertEqual(target(1, {}, MARKS, SELECTED), dict.fromkeys(SELECTED, 0))

    def test_order_and_inputs_are_preserved(self):
        keys = tuple(reversed(SELECTED))
        old = {"T599": 900, "T000": 875}
        marks = MARKS | {"NOT_NEEDED": None}
        flags = (dict(old), dict(marks))
        result = target(NAV, old, marks, keys)
        self.assertEqual(list(result), list(SELECTED))
        self.assertEqual(result["T000"], 875)
        self.assertNotIn("T599", result)
        self.assertEqual((old, marks), flags)

    def test_required_prices_include_previous_non_selected(self):
        with self.assertRaisesRegex(ValueError, r"^UNKNOWN:.*T599"):
            target(NAV, {"T599": 900}, dict.fromkeys(SELECTED, 1000), SELECTED)
        for args in (
            (None, {}, MARKS, SELECTED), (NAV, None, MARKS, SELECTED),
            (NAV, {}, None, SELECTED), (NAV, {}, MARKS, None),
            (NAV, {"T000": None}, MARKS, SELECTED),
            (NAV, {}, MARKS | {"T000": None}, SELECTED),
        ):
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, "^UNKNOWN"):
                weights(*args)

    def test_invalid_inputs_stop(self):
        for args in (
            (True, {}, MARKS, SELECTED), (NAV, {"T000": 0}, MARKS, SELECTED),
            (NAV, {"T000": False}, MARKS, SELECTED), (NAV, {"T000": 9.0}, MARKS, SELECTED),
            (NAV, {}, MARKS | {"T000": True}, SELECTED),
            (NAV, {}, MARKS | {"T000": 1.0}, SELECTED),
            (NAV, {}, MARKS | {"T000": -1}, SELECTED),
            (NAV, {}, MARKS, SELECTED[:7]), (NAV, {}, MARKS, SELECTED + ("T599",)),
            (NAV, {}, MARKS, SELECTED[:-1] + SELECTED[:1]),
            (NAV, {"T599": 10_001}, MARKS, SELECTED),
        ):
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, "^STOP"):
                target(*args)

    def test_exit_cost_constraints_and_exact_scenario_variance(self):
        signal = dict(step=0, h=SELECTED, active=SELECTED, marks=MARKS)
        _, package = static_study.observe(signal, {"T599": 10_000}, "PROBE")
        self.assertEqual((package["exit_micro"], package["continuous_exit_fee_micro"]), (NAV, 30_000_000))
        self.assertEqual(package["continuous_fee_micro"], 50_400_000)
        self.assertGreater(package["continuous_slack80_micro"], 0)
        self.assertGreater(package["continuous_slack10_min_micro"], 0)

        old = {"T000": 875, "T001": 901, "T599": 900}
        x = tuple(weights(NAV, old, MARKS, SELECTED).values())
        u = tuple(Fraction(old.get(key, 0), 10_000) for key in SELECTED)
        turnover = sum(abs(a - b) for a, b in zip(x, u)) + Fraction(9, 100)
        fee = Fraction(3, 10_000) * turnover
        base_return, amplitude = Fraction(21, 2000), Fraction(1, 5)
        multipliers = [
            1 - fee + sum(a * (base_return + sign * amplitude) for a, sign in zip(x, signs))
            for signs in product((-1, 1), repeat=8)
        ]
        mean = sum(multipliers) / 256
        var = sum((val - mean) ** 2 for val in multipliers) / 256
        self.assertEqual(mean, 1 - fee + base_return * sum(x))
        self.assertEqual(var, Fraction(1, 25) * sum(a * a for a in x))
        self.assertGreater(min(multipliers), 0)

    def test_individual_caps_cannot_certify_total(self):
        stock = 9 * 9_000_000_000
        whole, issue = static_study.slack(NAV, stock, 9_000_000_000)
        self.assertEqual((whole, issue), (-1_000_000_000, 1_000_000_000))


class StudyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture = load_fixture(REPO / FIXTURE)
        with patch.object(fixture, "outcome", side_effect=AssertionError("учет будущего выявлен")):
            cls.lots, cls.packages, cls.bounds = static_study.analyze(fixture)
        cls.static = static_study.summarize(cls.packages, cls.bounds)
        cls.months = archive.read_funnel(REPO / FUNNEL)
        cls.years, cls.windows, cls.mask = archive.analyze(cls.months)

    def test_static_counts_turnover_and_both_limits(self):
        self.assertEqual((len(self.lots), len(self.packages), len(self.bounds)), (10800, 1200, 4800))
        cash, eight = (self.static["states"][state] for state in static_study.STATES)
        self.assertEqual(cash["buy_names"], 4800)
        self.assertEqual(
            (eight["buy_names"], eight["hold_names"], eight["selected_sell_names"],
             eight["exit_names"], eight["exit_outside_active"], eight["equal_upper"]),
            (1200, 3600, 0, 1200, 1200, 14),
        )
        self.assertEqual(
            (eight["gross_micro"], eight["exit_micro"], eight["selected_gross_micro"]),
            (20_939_142_930_000, 10_769_894_240_000, 10_169_248_690_000),
        )
        for package in self.packages:
            self.assertEqual(package["gross_micro"], package["selected_gross_micro"] + package["exit_micro"])
            for state in ("continuous", "rounded"):
                self.assertGreater(package[f"{state}_slack10_min_micro"], 0)
                self.assertGreater(package[f"{state}_slack80_micro"], 0)

    def test_boundaries_and_first_state_examples(self):
        counts = self.static["boundary_probes"]
        self.assertEqual((counts["low_outside_buy"], counts["high_outside_sell"]), (4800, 4800))
        self.assertEqual(
            (counts["lower_continuous_equal"], counts["upper_continuous_equal"],
             counts["lower_continuous_buy_rounded_away"]), (9, 17, 4791),
        )
        first = self.static["first_cash"]
        self.assertEqual((first["buy_micro"], first["continuous_fee_micro"]), (67_961_300_000, 20_400_000))
        exits = [row for row in self.lots if row["step"] == 0 and row["action"] == "EXIT"]
        self.assertEqual([(r["key"], r["change"]) for r in exits], [("T598", -129), ("T599", -128)])

    def test_archive_telescoping_and_unknown_months(self):
        self.assertEqual(len(self.months), 600)
        self.assertEqual([r["known_months"] for r in self.windows], [300, 420, 480, 562])
        self.assertEqual([r["continuity_loss"] for r in self.windows], [35283, 46565, 52388, 60222])
        unknown = [row for row in self.months if row["status"] == "UNKNOWN"]
        self.assertEqual(len(unknown), 38)
        self.assertTrue(all(row["continuity_loss"] is None and row["p_loss"] >= 0 for row in unknown))
        for row in self.years + self.windows + self.mask:
            if row["known_months"]:
                self.assertEqual(row["p_loss"] + row["continuity_loss"] + row["h60_loss"], row["total_loss"])
            else:
                self.assertIsNone(row["h60"])
        full = self.windows[-1]
        self.assertEqual((full["members_all"], full["p_all"], full["p_loss_all"]), (300401, 296384, 4017))

    def test_archive_weighting_masks_and_largest_loss(self):
        earliest = self.windows[0]
        self.assertEqual(earliest["continuity_loss_pooled"], Fraction(35283, 149423))
        self.assertGreater(earliest["continuity_loss_month_mean"], earliest["continuity_loss_pooled"])
        expected_gaps = (Fraction(24145, 123009), Fraction(36077, 154850))
        self.assertEqual(tuple(r["continuity_loss_pooled"] for r in self.mask[-2:]), expected_gaps)
        data = archive.summarize(self.months, self.years, self.windows, self.mask)
        self.assertEqual(data["mask1_minus_mask0_widest_pooled"], expected_gaps[1] - expected_gaps[0])
        self.assertEqual(data["max_months"]["share"]["return_month"], "2002-08")
        self.assertEqual(data["max_months"]["count"]["continuity_loss"], 171)
        self.assertEqual(data["max_years"]["count"]["period"], "2002")

    def test_missing_fixture_preserves_independent_archive(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / FUNNEL.parent).mkdir(parents=True)
            for relative in (MANIFEST, FUNNEL):
                shutil.copyfile(REPO / relative, root / relative)
            out = root / "output"
            self.assertEqual(run(root, out), 2)
            result = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual((result["static_M"]["status"], result["archive"]["status"]), ("UNKNOWN", "OK"))
            self.assertTrue((out / "funnel_windows.csv").is_file())


if __name__ == "__main__":
    unittest.main()
