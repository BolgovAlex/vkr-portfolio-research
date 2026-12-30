import csv
import importlib.util
import json
import sys
import tempfile
import unittest
from fractions import Fraction
from itertools import combinations
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from attrition import diagnose, measure, pair_profile
from run import MAIN_FIELDS, analyze, run, summarize

ROOT = HERE.parents[4]


class SmallTests(unittest.TestCase):
    def test_exact_importlib_interface(self):
        spec = importlib.util.spec_from_file_location("r111_attrition", HERE / "attrition.py")
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertEqual(mod.diagnose([[0.2, 0.1]], [1, 0]), (1, [[0.2]]))

    def test_original_order_and_no_mutation(self):
        rows = [[0.2, 0.1, 0.3], [0.4, 0.2, 0.9]]
        flags = [1, 0, 1]
        before_rows = [row[:] for row in rows]
        count, result = diagnose(rows, flags)
        self.assertEqual(count, 2)
        self.assertEqual(result, [[0.2, 0.3], [0.4, 0.9]])
        assert result is not None
        result[0][0] = 9.0
        self.assertEqual(rows, before_rows)
        self.assertEqual(flags, [1, 0, 1])

    def test_unknown_and_full_exit_are_different(self):
        matrix = [[0.0, 1.0], [1.0, 0.0]]
        self.assertEqual(diagnose(matrix, [None, 0]), (None, None))
        self.assertEqual(diagnose(matrix, [0, 0]), (0, [[], []]))
        unknown, no_columns = measure(matrix, [None, 0], k=1), measure(matrix, [0, 0], k=1)
        self.assertEqual(unknown["tail_all"], no_columns["tail_all"])
        self.assertIsNone(unknown["den_kept"])
        self.assertEqual((no_columns["mass_kept"], no_columns["den_kept"]), (0, 0))
        self.assertIsNone(no_columns["tail_kept"])
        self.assertIsNone(no_columns["uniform_tail"])
        self.assertIsNone(measure(matrix, [1, 0], k=1)["delta"])

    def test_length_types_finiteness_and_negative_limit_are_strict(self):
        cases = (
            ([], []), ([[0.0], [0.0, 0.1]], [1]), ([[0.0]], [1, 0]), ([[0.0]], (1,)),
            ([[0.0]], [True]), ([[0.0]], [1.0]), ([[0.0]], [2]),
            ([[0.0, 0.1]], [None, True]), ([[0]], [1]),
            ([[float("nan")]], [1]), ([[float("inf")]], [1]), ([[-1.001]], [1]),
        )
        for matrix, flags in cases:
            with self.subTest(matrix=matrix, flags=flags), self.assertRaisesRegex(ValueError, "^STOP"):
                diagnose(matrix, flags)
        self.assertEqual(diagnose([[-1.0]], [1]), (1, [[-1.0]]))

    def test_all_ties_yield_exact_marginal_product(self):
        rows = [[0.0, 0.0, 1.0] for _ in range(60)]
        profile = pair_profile(rows)
        self.assertEqual(profile["tail"], Fraction(1, 100))
        self.assertEqual(profile["mass"], Fraction(9, 5))
        self.assertEqual(profile["fractional_boundary_columns"], 3)
        changed = measure(rows, [1, 0, 1])
        self.assertEqual(changed["tail_kept"], Fraction(1, 100))
        self.assertEqual(changed["delta"], 0)

    def test_tail_decomposition_with_a_fractional_boundary(self):
        matrix = [[0.0, 0.0, 1.0], [0.0, 0.0, 0.0], [0.0, 0.0, 1.0], [1.0, 0.0, 0.0]]
        stats = measure(matrix, [1, 1, 0], k=2)
        self.assertEqual((stats["mass_all"], stats["mass_kept"]), (Fraction(8, 3), Fraction(1)))
        self.assertEqual((stats["den_all"], stats["den_kept"]), (12, 4))
        self.assertEqual(stats["numerator_effect"] + stats["denominator_effect"], Fraction(1, 36))
        self.assertEqual(stats["delta"], stats["excess_mass_over_uniform"] / stats["den_kept"])
        self.assertEqual(stats["single_tail"], [Fraction(1, 4), Fraction(1, 6), Fraction(1, 4)])

    def test_uniform_expectation_against_every_subset(self):
        matrix = [[0.0, 0.0, 0.4, 0.2], [0.0, 0.1, 0.4, 0.3],
                  [0.1, 0.0, 0.5, 0.2], [0.3, 0.4, 0.5, 0.1]]
        origin = pair_profile(matrix, 2)
        for size in (2, 3, 4):
            observed = [measure(matrix, [int(i in chosen) for i in range(4)], 2)
                        for chosen in combinations(range(4), size)]
            self.assertEqual(sum(r["tail_kept"] for r in observed) / len(observed), origin["tail"])
            self.assertTrue(all(r["uniform_tail"] == origin["tail"] for r in observed))
            self.assertTrue(all(r["uniform_mass"] == sum(x["mass_kept"] for x in observed) / len(observed)
                                for r in observed))

    def test_duplicate_exit_in_two_groups_is_counted_once(self):
        ready = {425: {"signal": "2007-05-31", "status": "READY"}}
        matrix = [[0.0, 0.1, 0.2] for _ in range(60)]
        names = {(425, "FIRST"): ["A", "B", "C"], (425, "LAST"): ["A", "D", "E"]}
        matrices = {(425, group): matrix for group in ("FIRST", "LAST")}
        flag = {(425, key): int(key != "A") for key in ("A", "B", "C", "D", "E")}
        with patch("run.load_inputs", return_value=(list(ready.values()), ready, names, matrices, flag)):
            table = analyze(ROOT)
        self.assertEqual([r["dropped"] for r in table["attrition"]], [1, 1])
        self.assertEqual(table["exits"], [{"t": 425, "signal": "2007-05-31", "key": "A", "groups": "FIRST LAST"}])


class PublishedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables = analyze(ROOT)
        cls.summary = summarize(cls.tables, ROOT)

    def test_reconciled_dates_censored_right_edge_and_unions(self):
        self.assertEqual(self.summary["signal_calendar_counts"], {"NO_PANEL": 37, "READY": 175, "THIN": 27, "WARMUP": 61})
        self.assertEqual(len(self.tables["attrition"]), 350)
        terminal = [r for r in self.tables["attrition"] if r["t"] == 599]
        self.assertEqual(len(terminal), 2)
        self.assertTrue(all(r["known"] == 0 and r["kept"] is None and r["tail_kept"] is None
                            and r["tail_all"] is not None for r in terminal))
        self.assertEqual((self.summary["distinct_exit_signal_key_pairs"], self.summary["distinct_exit_keys"],
                          self.summary["exit_signal_dates"]), (58, 58, 32))

    def test_group_distributions_and_mean_changes_exact(self):
        by = {(r["group"], r["scope"]): r for r in self.tables["group_effects"]}
        first, last = by["FIRST", "AFFECTED"], by["LAST", "AFFECTED"]
        self.assertEqual((first["compared_dates"], first["increase_dates"], first["decrease_dates"]), (18, 10, 8))
        self.assertEqual((last["compared_dates"], last["increase_dates"], last["decrease_dates"]), (20, 14, 6))
        self.assertEqual(by["FIRST", "ALL_KNOWN"]["mean_delta"], Fraction(10477, 627026400))
        self.assertEqual(by["LAST", "ALL_KNOWN"]["mean_delta"], Fraction(36557, 376215840))
        self.assertEqual(first["mean_delta"], Fraction(10477, 64864800))
        self.assertEqual(last["mean_delta"], Fraction(36557, 43243200))

    def test_worst_absolute_example_and_single_removal_range(self):
        r = self.tables["extremes"]["LAST"]
        self.assertEqual((r["t"], r["mass_all"], r["mass_kept"], r["den_all"], r["den_kept"]), (444, 213, 186, 7200, 5460))
        self.assertEqual(r["delta"], Fraction(979, 218400))
        self.assertEqual((r["numerator_effect"], r["denominator_effect"]), (-Fraction(3, 800), Fraction(899, 109200)))
        one = next(row for row in self.tables["single_deletion"] if row["t"] == 426 and row["group"] == "FIRST")
        self.assertEqual((one["min_delta"], one["max_delta"]), (-Fraction(11, 6300), Fraction(1, 525)))
        self.assertEqual(one["actual_tail"], one["max_tail"])
        self.assertEqual(one["observed_key"], "Abc5114cd28186668")
        self.assertEqual(len(self.tables["single_deletion"]), 28)

    def test_public_contract_csv_blanks_and_json_null(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "output"
            run(ROOT, out)
            with (out / "attrition.csv").open(newline="", encoding="utf-8") as file:
                reader = csv.DictReader(file)
                self.assertEqual(tuple(reader.fieldnames or ()), MAIN_FIELDS)
                final = list(reader)[-1]
            self.assertEqual((final["t"], final["known"], final["kept"], final["tail_kept"]), ("599", "0", "", ""))
            json_summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(json_summary["market_run"], "STOP")
            self.assertEqual(json_summary["next_at_last_signal"], "UNKNOWN")
            self.assertEqual(len(list(out.iterdir())), 7)
