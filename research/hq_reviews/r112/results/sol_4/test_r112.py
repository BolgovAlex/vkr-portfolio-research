import csv
import importlib.util
import json
import sys
import tempfile
import unittest
from fractions import Fraction
from itertools import combinations, product
from math import comb
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from analysis import FREQ_FIELDS, _pair_totals, _presence_case, _presence_view, calibration_rates, outcome_value
from calibration import counts, shift_bounds
from run import build, run, summarize

ROOT = HERE.parents[4]


class CountTests(unittest.TestCase):
    def test_exact_importlib_interface(self):
        spec = importlib.util.spec_from_file_location("r112_calibration", HERE / "calibration.py")
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertEqual(mod.counts([1, 0, None, 1, None]), (3, 2, 3, 1, 1, 6))

    def test_edges_and_no_mutation(self):
        bits = [None] * 16
        self.assertEqual(counts(bits), (0, 0, 0, 0, 0, 120))
        self.assertEqual(bits, [None] * 16)
        self.assertEqual(counts([1, 0]), (2, 1, 1, 0, 0, 0))
        self.assertEqual(counts([1, 1]), (2, 2, 1, 1, 1, 1))

    def test_invalid_length_value_and_type(self):
        for bits in ([], [1], [1] * 17, (0, 1), [False, 1], [0.0, 1], [2, 0], ["1", 1]):
            with self.subTest(bits=bits), self.assertRaisesRegex(ValueError, "^STOP"):
                counts(bits)

    def test_all_small_completions_attain_reported_pair_bounds(self):
        for size in range(2, 7):
            pairs = list(combinations(range(size), 2))
            for vec in product((None, 0, 1), repeat=size):
                unknown = [i for i in range(size) if vec[i] is None]
                observed = sum(vec[i] is not None and vec[j] is not None for i, j in pairs)
                joint = sum(vec[i] == 1 and vec[j] == 1 for i, j in pairs)
                attainable = []
                for fill in product((0, 1), repeat=len(unknown)):
                    completion = list(vec)
                    for i, bit in zip(unknown, fill, strict=True):
                        completion[i] = bit
                    attainable.append(sum(completion[i] == 1 and completion[j] == 1 for i, j in pairs))
                self.assertEqual(counts(list(vec)), (size - len(unknown), vec.count(1), observed, joint,
                                                     min(attainable), max(attainable)))

    def test_selection_bounds_share_the_same_unknown_on_both_sides(self):
        kept = [1, None, None]
        excluded = [1, 0, None]
        for den_all, den_kept in ((15, 3), (240, 150)):
            all_shifts = []
            for first, second, third in product((0, 1), repeat=3):
                keep_hit = 1 + first + second
                total_hit = keep_hit + 1 + third
                all_shifts.append(Fraction(comb(keep_hit, 2), den_kept) - Fraction(comb(total_hit, 2), den_all))
            self.assertEqual(shift_bounds(kept, excluded, den_all, den_kept), (min(all_shifts), max(all_shifts)))

    def test_observed_forecast_is_for_the_observed_pair_only(self):
        bits = [1, 1, None]
        predictions = {(0, 1): (0, 360, 0, 360), (0, 2): (360, 0, 0, 360), (1, 2): (360, 0, 0, 360)}
        totals = _pair_totals(bits, predictions, [0, 1, 2])
        row = calibration_rates(totals, historical_hits=7, observed_historical_hits=4, k=2)
        self.assertEqual((row["known_pairs"], row["joint_observed"], row["joint_full_lower"], row["joint_full_upper"]),
                         (1, 1, Fraction(1, 3), Fraction(1)))
        self.assertEqual((row["SYNC_forecast_observed"], row["SYNC_forecast_full"]), (0, Fraction(1, 15)))
        self.assertEqual((row["single_hist_forecast_observed"], row["single_hist_forecast_full"]),
                         (Fraction(1, 30), Fraction(7, 180)))

    def test_fewer_than_two_is_distinct_from_unknown_panel(self):
        probs = {(0, 1): (0, 0, 0, 0)}
        bits = [0, 1]
        total = _pair_totals(bits, probs, [0, 1])
        known = _presence_view(_presence_case(bits, probs, total, [1, 0], 500))
        unknown = _presence_view(_presence_case(bits, probs, total, [None, None], 599))
        self.assertEqual((known["status"], known["reason"]), ("UNDEFINED", "FEWER_THAN_TWO"))
        self.assertEqual((unknown["status"], unknown["reason"]), ("UNKNOWN", "RIGHT_EDGE"))
        self.assertEqual(known["all_observed_pairs"], unknown["all_observed_pairs"])
        self.assertIsNone(unknown["kept_pairs"])

    def test_strict_outcome_timing_in_summer_and_at_last_boundary(self):
        row = dict(state="KNOWN", source="observed_saved_snapshot_proxy", end="2021-06-30",
                   end_expected="2021-06-30", available="2021-06-30T20:01:00+00:00", value=0.1)
        self.assertEqual(outcome_value(row, "2021-06-30"), 0.1)
        with self.assertRaisesRegex(ValueError, "^STOP"):
            outcome_value(dict(row, available="2021-06-30T20:00:00+00:00"), "2021-06-30")
        with self.assertRaisesRegex(ValueError, "^STOP"):
            outcome_value(dict(row, end="2021-12-31", end_expected="2021-12-31",
                               available="2022-01-01T00:00:00+00:00"), "2021-12-31")
        self.assertIsNone(outcome_value(dict(row, state="TIME", value=None), "2021-06-30"))


class PublishedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables = build(ROOT)
        cls.summary = summarize(cls.tables, ROOT)

    def test_full_and_observed_release_denominators(self):
        self.assertEqual(len(self.tables["frequency"]), 1050)
        self.assertEqual(self.summary["unique_outcome_states"], {"KNOWN": 5575, "STATUS": 16})
        k6 = {r["group"]: r for r in self.tables["calibration_summary"] if r["k"] == 6}
        self.assertEqual((k6["FIRST"]["known_slots"], k6["FIRST"]["hit"], k6["FIRST"]["known_pairs"],
                          k6["FIRST"]["joint"]), (2791, 302, 20866, 712))
        self.assertEqual((k6["LAST"]["known_slots"], k6["LAST"]["hit"], k6["LAST"]["known_pairs"],
                          k6["LAST"]["joint"]), (2793, 324, 20896, 812))
        self.assertEqual(k6["FIRST"]["joint_full_upper"], Fraction(729, 21000))
        self.assertEqual(k6["LAST"]["joint_full_upper"], Fraction(836, 21000))
        for row in k6.values():
            self.assertEqual(row["pairs"], 21000)
            self.assertEqual(row["IND_forecast_observed"], Fraction(1, 100))
            self.assertGreater(row["SYNC_gap_full_lower"], 0)
            self.assertLess(row["SORT_gap_full_upper"], 0)

    def test_hits_histogram_and_exact_dates_at_least_four(self):
        self.assertEqual([(r["min_dates_with_at_least_4"], r["max_dates_with_at_least_4"])
                          for r in self.tables["at_least_four"]], [(25, 25), (29, 29)])
        for group, n in (("FIRST", 167), ("LAST", 169)):
            self.assertEqual(sum(r["fully_known_exact_dates"] for r in self.tables["multiplicity"]
                                 if r["group"] == group), n)
        self.assertTrue(all(r["history_threshold_expansions"] == r["outcome_threshold_equalities"] == 0
                            for r in self.tables["calibration_summary"]))

    def test_presence_change_uses_common_dates_and_disjoint_missing_exclusions(self):
        rows = {r["group"]: r for r in self.tables["presence_summary"] if r["k"] == 6}
        for group, expected in (("FIRST", (203, 134, 20543, 704)), ("LAST", (387, 104, 20389, 799))):
            r = rows[group]
            self.assertEqual((r["excluded_observed_price_pairs"], r["excluded_missing_price_pairs"],
                              r["kept_observed_pairs"], r["kept_joint_observed"]), expected)
            self.assertEqual((r["dates_compared"], r["kept_missing_price_pairs"], r["unknown_presence_dates"]), (174, 0, 1))
            self.assertLess(r["selection_change_full_equal_lower"], 0)
            self.assertGreater(r["selection_change_full_equal_upper"], 0)
        self.assertEqual(rows["FIRST"]["selection_change_observed"], Fraction(704, 20543) - Fraction(712, 20746))
        self.assertEqual(rows["LAST"]["selection_change_observed"], Fraction(799, 20389) - Fraction(812, 20776))

    def test_final_unknown_presence_keeps_price_outcome(self):
        for row in self.tables["right_edge"]:
            self.assertEqual((row["t"], row["status"], row["reason"], row["all_observed_pairs"]),
                             (599, "UNKNOWN", "RIGHT_EDGE", 120))
            self.assertIsNone(row["kept_pairs"])

    def test_public_csv_schema_and_blank_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "output"
            run(ROOT, out)
            with (out / "frequency.csv").open(newline="", encoding="utf-8") as file:
                reader = csv.DictReader(file)
                self.assertEqual(tuple(reader.fieldnames or ()), FREQ_FIELDS)
                self.assertEqual(len(list(reader)), 1050)
            with (out / "presence_by_date.csv").open(newline="", encoding="utf-8") as file:
                terminal = list(csv.DictReader(file))[-1]
            self.assertEqual((terminal["t"], terminal["kept_pairs"]), ("599", ""))
            summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["market_run"], "STOP")
            self.assertIsNone(summary["right_edge"][-1]["kept_pairs"])
            self.assertEqual(len(list(out.iterdir())), 8)
