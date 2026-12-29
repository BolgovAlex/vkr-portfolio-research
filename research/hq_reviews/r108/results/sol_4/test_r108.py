import csv
import importlib.util
import json
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from price_coverage import ALL, GROUP_COLUMNS, KNOWN_SIZE, aggregate, analyze, decompose, prepare, threshold_effect
from run import R108, read_rows, render_section, run

ROOT = HERE.parents[4]


class BoundsTests(unittest.TestCase):
    def test_importlib_public_module(self):
        spec = importlib.util.spec_from_file_location("r108_pure", HERE / "price_coverage.py")
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertIsNone(mod.decompose({"n": 0})["quote_gain"])

    def test_disjoint_decomposition_and_bounds(self):
        counts = dict(n=8, positive=6, negative=1, zero=0, blank=1, full=4, signed=6, gap1=2, gap2_5=1, gap6plus=1)
        cell = decompose(counts)
        self.assertEqual((cell["deficit"], cell["signal_deficit"], cell["history_deficit"]), (4, 2, 2))
        self.assertEqual((cell["quote_gain"], cell["strict_one_gap_cap"]), (2, 6))
        self.assertEqual((cell["signal_gap1_lower"], cell["signal_gap1_upper"]), (0, 2))
        self.assertEqual((cell["signal_quote_gain_lower"], cell["signal_quote_gain_upper"]), (0, 1))
        self.assertEqual((cell["signed_plus_strict_gap1_lower"], cell["signed_plus_strict_gap1_upper"]), (6, 8))
        self.assertEqual(counts["n"], 8)
        self.assertNotIn("deficit", counts)

    def test_both_intersection_extremes_attainable_with_same_marginals(self):
        def observe(probes):
            histories = [values + [10] * (253 - len(values)) for values in probes]
            gap = [sum(x is None or x <= 0 for x in history) for history in histories]
            signed = [all(x not in (0, None) for x in history) for history in histories]
            return (
                dict(n=3, positive=3, negative=0, zero=0, blank=0, full=gap.count(0), signed=sum(signed),
                     gap1=gap.count(1), gap2_5=gap.count(2), gap6plus=0),
                sum(loss == 1 and admitted for loss, admitted in zip(gap, signed, strict=True)),
            )

        left, overlap_max = observe([[-10], [0, 0], [0, 0]])
        right, overlap_min = observe([[None], [-10, -10], [0, 0]])
        self.assertEqual(left, right)
        cell = decompose(left)
        self.assertEqual((cell["quote_gap1_overlap_lower"], cell["quote_gap1_overlap_upper"]),
                         (overlap_min, overlap_max))

    def test_bad_signal_only_gap_can_be_exact_in_unknown_size(self):
        cell = decompose(dict(n=5, positive=0, negative=4, zero=0, blank=1,
                              full=0, signed=3, gap1=2, gap2_5=3, gap6plus=0))
        self.assertEqual((cell["signal_gap1_lower"], cell["signal_gap1_upper"]), (2, 2))
        self.assertEqual((cell["signal_quote_gain_lower"], cell["signal_quote_gain_upper"]), (3, 3))

    def test_invalid_counts_stop(self):
        for inputs in ({"n": True}, {"full": 1.0}, {"n": 2, "positive": 3},
                       {"full": 4, "positive": 3}, {"signed": 2, "positive": 0, "negative": 1},
                       {"n": 7, "full": 1, "gap1": 1, "gap2_5": 1, "gap6plus": 1}):
            with self.subTest(inputs=inputs), self.assertRaisesRegex(ValueError, "^STOP"):
                decompose(inputs)

    def test_partial_cells_preserve_the_independent_conclusion(self):
        cell = decompose({"n": 11, "positive": 10, "full": 9, "gap1": 1})
        self.assertEqual((cell["deficit"], cell["signal_deficit"], cell["history_deficit"]), (2, 1, 1))
        self.assertEqual(cell["strict_one_gap_cap"], 10)
        self.assertIsNone(cell["quote_gain"])
        self.assertIsNone(cell["quote_gap1_overlap_upper"])

    def test_threshold_touch_and_partial_upper(self):
        rows = [
            {"scopes": {ALL: {"full": 999, "signed": 1000}, (1, "ALL"): {"quote_gain": 1},
                        (2, "ALL"): {"quote_gain": 0}, (3, "ALL"): {"quote_gain": 0}}},
            {"scopes": {ALL: {"full": 1000, "signed": None}}},
            {"scopes": {ALL: {"full": None, "signed": 999}}},
            {"scopes": {ALL: {"full": None, "signed": 1000}}},
        ]
        effect = threshold_effect(rows, ALL, 1000)
        self.assertEqual((effect["switch_months_lower"], effect["switch_months_upper"]), (1, 2))
        self.assertEqual(effect["ex1_alone_bridges_observed"], 1)
        self.assertEqual(effect["ex1_necessary_on_switches_observed"], 1)
        self.assertEqual(effect["ex2_necessary_on_switches_observed"], 0)
        self.assertEqual(effect["status"], "UNKNOWN")


class ArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.month_rows = list(read_rows(ROOT / R108 / "shared/months.csv"))
        cls.group_rows = list(read_rows(ROOT / R108 / "reference/groups.csv", grouped=True))
        cls.prepared = prepare(cls.month_rows, cls.group_rows)
        cls.report = analyze(cls.month_rows, cls.group_rows)

    def test_calendar_and_explicit_empty_group(self):
        first, last = self.prepared[0], self.prepared[-1]
        self.assertEqual(len(self.prepared), 600)
        self.assertEqual((first["return_month"], first["signal"]), ("1972-01", "1971-12-31"))
        self.assertEqual((last["return_month"], last["signal"]), ("2021-12", "2021-11-30"))
        empty = aggregate([first], (3, "SMALL"))
        self.assertEqual((empty["n"], empty["observed_months"], empty["status"]), (0, 1, "OK"))
        self.assertIsNone(empty["full_rate_exact"])

    def test_missing_group_not_imputed_from_shared_totals(self):
        missing = prepare(self.month_rows, self.group_rows[1:])
        self.assertEqual(missing[0]["scopes"][ALL]["full"], 1122)
        self.assertIsNone(missing[0]["scopes"][ALL]["signal_gap1_lower"])
        lost = aggregate(missing[:12], (1, "SMALL"))
        self.assertEqual((lost["n"], lost["observed_months"], lost["status"]), (None, 11, "UNKNOWN"))
        self.assertEqual(missing[0]["scopes"][3, "SMALL"]["n"], 0)
        article = render_section({}, {"breakdown": [lost]})
        self.assertIn("Полнота хотя бы одного разреза UNKNOWN", article)
        self.assertNotIn("25 лет", article)

    def test_source_unknown_masks_dependent_group_counts(self):
        monthly = [dict(self.month_rows[0], status="UNKNOWN"), *self.month_rows[1:]]
        for damaged in (monthly, self.month_rows[1:]):
            with self.subTest(months=len(damaged)):
                missing = prepare(damaged, self.group_rows)
                self.assertIsNone(missing[0]["scopes"][ALL]["n"])
                self.assertIsNone(missing[0]["scopes"][1, "SMALL"]["full"])
                self.assertEqual(missing[1], self.prepared[1])

    def test_duplicate_and_inconsistent_size_or_total_stop(self):
        cases = (
            (self.month_rows + self.month_rows[:1], self.group_rows),
            (self.month_rows, self.group_rows + self.group_rows[:1]),
            (self.month_rows, [dict(self.group_rows[0], negative=1, positive=874), *self.group_rows[1:]]),
            ([dict(self.month_rows[0], ex1=1330), *self.month_rows[1:]], self.group_rows),
            (self.month_rows, [dict(self.group_rows[0], full=478, gap1=107), *self.group_rows[1:]]),
        )
        for months, groups in cases:
            with self.subTest(months=len(months), groups=len(groups)), self.assertRaisesRegex(ValueError, "^STOP"):
                prepare(months, groups)

    def test_prefix_independent_of_later_signals(self):
        prefix = prepare(self.month_rows[:300], self.group_rows[:3600])
        self.assertEqual(prefix[:300], self.prepared[:300])
        self.assertIsNone(prefix[300]["scopes"][ALL]["full"])

    def test_archive_four_widths_and_group_denominator(self):
        rows = self.report["breakdown"]
        market = [r for r in rows if (r["exchange"], r["size"]) == ALL]
        self.assertEqual([r["full"] for r in market], [968556, 1221007, 1307606, 1431265])
        self.assertEqual([r["signed"] for r in market], [1303683, 1961531, 2233083, 2652007])
        self.assertEqual([r["signal_gap1_lower"] for r in market], [509, 723, 823, 947])
        self.assertTrue(all(r["signal_gap1_lower"] == r["signal_gap1_upper"] for r in market))
        self.assertEqual([r["quote_gap1_overlap_lower"] for r in market], [3509, 7279, 10056, 15715])
        self.assertEqual([r["quote_gap1_overlap_upper"] for r in market], [40648, 72401, 83868, 102167])
        self.assertEqual([r["strict_one_gap_cap"] for r in market], [1009548, 1293805, 1392015, 1534092])
        r25 = market[0]
        self.assertEqual((r25["signal_deficit"], r25["history_deficit"]), (50617, 387434))
        self.assertEqual((r25["signal_quote_gain_lower"], r25["signal_quote_gain_upper"]), (44068, 44068))
        self.assertEqual(r25["full_rate_exact"], str(Fraction(968556, 1406607)))
        small_nasdaq = next(r for r in rows if (r["years"], r["exchange"], r["size"]) == (25, 3, "SMALL"))
        self.assertEqual((small_nasdaq["deficit"], small_nasdaq["quote_gain"]), (260296, 216381))

    def test_unknown_size_sensitivity_thresholds_and_peaks(self):
        known = next(r for r in self.report["breakdown"] if r["years"] == 25 and
                     (r["exchange"], r["size"]) == KNOWN_SIZE)
        self.assertEqual((known["n"], known["full"], known["quote_gain"]), (1355990, 968556, 291059))
        threshold = {(r["years"], r["scope"], r["threshold"]): r for r in self.report["thresholds"]}
        self.assertEqual([threshold[25, "ALL", t]["switch_months_lower"] for t in (1000, 2000, 3000)], [0, 0, 34])
        self.assertEqual([threshold[50, "ALL", t]["switch_months_lower"] for t in (1000, 2000, 3000)], [47, 251, 304])
        self.assertEqual([threshold[50, "KNOWN", t]["switch_months_lower"] for t in (1000, 2000, 3000)], [47, 156, 170])
        self.assertEqual(threshold[50, "ALL", 3000]["ex3_necessary_on_switches_observed"], 238)
        peak = next(r for r in self.report["peaks"] if (r["years"], r["scope"], r["rank"]) == (50, "ALL", 1))
        self.assertEqual((peak["return_month"], peak["signal"], peak["quote_gain"]), ("1988-12", "1988-11-30", 3890))
        self.assertEqual([peak[f"ex{e}_quote_gain"] for e in (1, 2, 3)], [288, 535, 3067])

    def test_public_output_contract_and_statuses(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "output"
            run(ROOT, out)
            with (out / "groups.csv").open(newline="", encoding="utf-8") as file:
                reader = csv.DictReader(file)
                self.assertEqual(tuple(reader.fieldnames or ()), GROUP_COLUMNS)
                groups = list(reader)
            self.assertEqual(len(groups), 48)
            with (out / "annual.csv").open(newline="", encoding="utf-8") as file:
                self.assertEqual(len(list(csv.DictReader(file))), 600)
            summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["execution_price"], "UNKNOWN")
            self.assertEqual(summary["wide_market_run"], "STOP")
            self.assertEqual(summary["wide_market_account_years"], 0)
            self.assertEqual(len(list(out.iterdir())), 8)
