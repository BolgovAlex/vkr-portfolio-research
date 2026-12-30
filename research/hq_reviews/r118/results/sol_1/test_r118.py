import csv
import json
import tempfile
import unittest
from itertools import combinations, product
from pathlib import Path

from api import bounds, three_union_bounds
from inputs import _group_reasons
from run import BASE, TABLES, calculate, verify_inputs, write_result
from study import _monthly, _strict_end_out


ROOT = Path(__file__).resolve().parents[5]


class BoundsTests(unittest.TestCase):
    def test_empty_short_and_unknown(self):
        self.assertEqual(bounds(0, 0, 0), (0, 0))
        self.assertEqual(bounds(8, 8, 8), (8, 8))
        self.assertIsNone(bounds(7, 5, 8))
        self.assertIsNone(bounds(10, None, 8))
        self.assertIsNone(bounds(None, 0, 8))
        self.assertIsNone(three_union_bounds(7, 5, 8))

    def test_conflicting_cardinalities(self):
        for args in ((8, 9, 8), (-1, 0, 0), (3, 0, -1), (3, 0.0, 2), (True, 1, 1)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                bounds(*args)

    def test_all_single_and_triple_endpoints_on_small_sets(self):
        for n in range(6):
            for k in range(n + 1):
                chosen = [set(items) for items in combinations(range(n), k)]
                for b in range(n + 1):
                    affected = set(range(b))
                    hits = [s & affected for s in chosen]
                    expected_single = {len(s) for s in hits}
                    expected_triple = {len(first | second | third) for first, second, third in product(hits, repeat=3)}
                    low, high = bounds(n, b, k)
                    union_low, union_high = three_union_bounds(n, b, k)
                    self.assertEqual(expected_single, set(range(low, high + 1)))
                    self.assertEqual(expected_triple, set(range(union_low, union_high + 1)))

    def test_joint_nested_intervals_and_same_basket_ideal_repair(self):
        n, b, e, last = 6, 4, 2, 1
        for k in range(n + 1):
            hits = set()
            for items in combinations(range(n), k):
                h, p, fixed = (sum(issue < threshold for issue in items) for threshold in (b, e, last))
                hits.add((h, p, fixed))
                self.assertEqual(h - fixed, sum(last <= i < b for i in items))
            feasible = {
                (h, p, fixed) for h, p, fixed in product(range(k + 1), repeat=3)
                if 0 <= fixed <= last and 0 <= p - fixed <= e - last and 0 <= h - p <= b - e
                and 0 <= k - h <= n - b
            }
            self.assertEqual(hits, feasible)
            for h in {row[0] for row in hits}:
                repairs = {row[2] for row in hits if row[0] == h}
                self.assertEqual(bounds(b, last, h), (min(repairs), max(repairs)))

    def test_future_outcome_changes_only_diagnostic_bounds(self):
        before = dict(
            month="2020-03", signal="2020-02-28", end="2020-03-31", p60=10, strict_p60=10,
            p60_incomplete=0, p60_no_positive=0, p60_incomplete_positive=0, last_only=0, last_no_ret=0,
            prior_break=0, p_label=12, p_left=3,
        )
        after = before | dict(strict_p60=7, p60_incomplete=3, p60_no_positive=1,
                              p60_incomplete_positive=2, last_only=1, p_label=9)
        clear, possible = (_monthly(row, 8) for row in (before, after))
        self.assertEqual((clear["n"], possible["n"]), (10, 10))
        self.assertEqual((clear["incomplete_state"], possible["incomplete_state"]), ("NO_TOUCH", "INEVITABLE"))
        self.assertEqual((possible["incomplete_min"], possible["incomplete_max"]), (1, 3))

    def test_unknown_subset_end_membership_is_bounded_inside_p9(self):
        self.assertEqual(_strict_end_out(dict(p_label=10, p_left=8, strict_p60=5)), (3, 5))
        self.assertEqual(_strict_end_out(dict(p_label=10, p_left=3, strict_p60=5)), (0, 3))
        self.assertIsNone(_strict_end_out(dict(p_label=10, p_left=None, strict_p60=5)))


class ReasonsTests(unittest.TestCase):
    def setUp(self):
        self.wide = [dict(month="2000-01", p60_no_positive=1, last_only=0, last_no_ret=0, prior_break=1)]
        self.reason = dict(month="2000-01", price="absent", membership="absent", cause="prior_break", n="1")

    def test_missing_and_duplicate_reason_cells_stop(self):
        for raw in ([], [self.reason, self.reason]):
            with self.subTest(raw=raw), self.assertRaisesRegex(ValueError, "STOP"):
                _group_reasons(raw, self.wide)

    def test_absent_row_cannot_count_as_out_of_membership(self):
        with self.assertRaisesRegex(ValueError, "STOP"):
            _group_reasons([self.reason | {"membership": "out"}], self.wide)


class ProjectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables, cls.receipt = calculate(ROOT)
        cls.horizons = {(r["years"], r["k"], r["metric"]): r for r in cls.tables[1]}

    def test_horizons_and_explicit_missing_prehistory(self):
        expected = {
            25: (300, 0, 300, 300),
            35: (420, 0, 418, 413),
            40: (480, 0, 477, 460),
            50: (540, 60, 531, 493),
        }
        for years, (months, missing, incomplete, no_positive) in expected.items():
            for k in (8, 16):
                i = self.horizons[years, k, "incomplete"]
                e = self.horizons[years, k, "no_positive"]
                self.assertEqual((i["scored_months"], i["missing_months"], i["possible"], e["possible"]),
                                 (months, missing, incomplete, no_positive))
                self.assertEqual((i["inevitable"], e["inevitable"]), (0, 0))
        self.assertEqual(self.receipt["first_p60"], "1977-01")
        self.assertEqual(self.receipt["min_unaffected_p60"], 583)

    def test_ideal_repair_retains_prior_breaks_and_positive_incomplete(self):
        summaries = {(r["years"], r["k"]): r for r in self.receipt["repair"]}
        for k in (8, 16):
            r25 = summaries[25, k]
            self.assertEqual((r25["can_clear_same_basket_months"], r25["sum_monthly_reduction_max"]), (31, 36))
            self.assertEqual(self.horizons[25, k, "after_incomplete"]["problem_month_issue_pairs"], 4109)
            self.assertEqual(self.horizons[25, k, "after_no_positive"]["problem_month_issue_pairs"], 3393)
            self.assertEqual(summaries[50, k]["no_longer_possible"], {
                "incomplete": [], "no_positive": ["1978-02", "1982-03", "1984-05", "1984-06"],
            })

    def test_breakdown_and_end_of_month_membership(self):
        causes = self.receipt["reasons_by_horizon"]["25"]
        self.assertEqual(causes["cause"], {"last_only": 36, "last_no_ret": 176, "prior_break": 3217})
        self.assertEqual(causes["price"], {"quote": 45, "zero": 0, "blank": 284, "absent": 3100})
        self.assertEqual(causes["membership"], {"in": 216, "out": 113, "unknown": 0, "absent": 3100})
        end = self.receipt["strict_end_out"]["25"]
        self.assertEqual((end["p9"], end["p60_sum_monthly_min"], end["p60_sum_monthly_max"]), (81, 0, 81))

    def test_three_set_witness_has_exact_shared_upper_bound(self):
        example = next(r for r in self.receipt["union_examples_25y"]
                       if r["k"] == 16 and r["metric"] == "incomplete")
        self.assertEqual((example["month"], example["n"], example["b"]), ("1997-12", 1529, 16))
        self.assertEqual((example["separate_sum"], example["union_min"], example["union_max"]), (48, 0, 16))

    def test_sparse_outputs_include_stop_and_unknown(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder)
            write_result(ROOT, output)
            self.assertEqual({p.name for p in output.iterdir()}, {*TABLES, "summary.json", "section.md"})
            with (output / "monthly.csv").open(newline="", encoding="utf-8") as stream:
                first = next(csv.DictReader(stream))
            self.assertEqual((first["month"], first["n"], first["incomplete_max"], first["incomplete_state"]),
                             ("1972-01", "UNKNOWN", "UNKNOWN", "UNKNOWN"))
            receipt = json.loads((output / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(receipt["limits"]["market_run"], "STOP")
            self.assertEqual(receipt["limits"]["actual_selection_and_ranks"], "UNKNOWN")

    def test_tampered_manifest_stops_before_reading_tables(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / BASE).mkdir(parents=True)
            (root / BASE / "sol_1.sha256").write_text("different manifest\n")
            with self.assertRaisesRegex(ValueError, "STOP"):
                verify_inputs(root)


if __name__ == "__main__":
    unittest.main()
