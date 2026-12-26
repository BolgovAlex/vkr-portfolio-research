from dataclasses import replace
from itertools import product
import json
from math import comb
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from measurement import (
    BOOKS, MICRO, MODES, THRESHOLDS, Form, Interval, Record,
    common_difference, interval, joint_search, least_lex_threshold, nested_order, separate_difference,
)
from run import INPUTS, calculate, load_pinned, read_forms, read_records, run


ROOT = HERE.parents[4]


class MeasurementTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        key_rows, form_rows, allocations = load_pinned(ROOT)
        cls.records, marks = read_records(key_rows)
        cls.forms = read_forms(form_rows, allocations, cls.records, marks)
        cls.tables, cls.outside = calculate(cls.records, cls.forms)

    def test_exact_bounds_signed_edges_and_open_infinity(self):
        records = {"p": Record(5, 4, 8, True, "P"), "d": Record(9, 0, 9, False, "D")}
        form = Form(11, {"p": -2, "d": 3}, 28)
        exhaustive = [11 - 2 * p + 3 * d for p, d in product(range(4, 9), (0, 9))]
        self.assertEqual(interval(form, records, "BAND20", ()),
                         Interval(min(exhaustive), max(exhaustive)))
        self.assertEqual(interval(form, records, "OPEN", ()), Interval(None, 38))
        self.assertEqual(interval(form, records, "OPEN", ("p",)), Interval(1, 28))
        self.assertEqual(interval(common_difference(form, form), records, "OPEN", ()),
                         Interval(0, 0))
        self.assertEqual(separate_difference(Interval(None, 38), Interval(None, 38)),
                         Interval(None, None))

    def test_bounds_cover_all_states_and_match_published_nav(self):
        rows = self.tables["bounds.csv"]
        self.assertEqual(len(rows), 72)
        self.assertFalse(self.outside)
        for row in rows:
            if row["fixed_group"] == "ALL":
                self.assertEqual(row["min_micro"], row["known_micro"])
                self.assertEqual(row["max_micro"], row["known_micro"])
        full = {row["model"]: row["known_micro"] for row in rows
                if row["mode"] == "OPEN" and row["variant"] == "FULL" and row["fixed_group"] == "ALL"}
        self.assertEqual(full, {"H": 96247122347, "B": 98539326018, "M": 96308984605})

    def test_sharing_cancels_common_quantities(self):
        rows = {(r["mode"], r["fixed_group"], r["model"]): r
                for r in self.tables["difference_bounds.csv"]}
        h = rows["BAND20", "NONE", "H"]
        self.assertEqual((h["common_min_micro"], h["common_max_micro"]),
                         (-11941800349, 11813004651))
        self.assertEqual((h["common_width_micro"], h["separate_width_micro"], h["width_saved_micro"]),
                         (23754805000, 57152645000, 33397840000))
        self.assertEqual(rows["OPEN", "NONE", "H"]["common_min_micro"], "-INF")
        self.assertEqual(rows["OPEN", "NONE", "H"]["common_max_micro"], "+INF")
        self.assertEqual(rows["OPEN", "NONE", "H"]["width_saved_micro"], "")
        for mode, book in product(MODES, BOOKS):
            self.assertGreater(rows[mode, "PRICES", book]["common_min_micro"], 0)

    def test_single_curves_nested_and_lex_witness_at_threshold(self):
        expected_exact = {"H": 13, "B": 9, "M": 13}
        curves = self.tables["width_curve.csv"]
        for mode, book in product(MODES, BOOKS):
            rows = [r for r in curves if (r["mode"], r["model"]) == (mode, book)]
            self.assertEqual([r["records"] for r in rows], list(range(30)))
            fixed = set()
            previous = float("inf")
            for row in rows:
                if row["reveal_key"]:
                    self.assertNotIn(row["reveal_key"], fixed)
                    fixed.add(row["reveal_key"])
                self.assertEqual(fixed, set(row["fixed_keys"].split()))
                width = float("inf") if row["width_micro"] == "+INF" else row["width_micro"]
                self.assertLessEqual(width, previous)
                previous = width
            exact = next(r for r in rows if r["width_micro"] == 0)
            self.assertEqual(exact["records"], expected_exact[book])
            self.assertEqual(exact["min_micro"], exact["known_micro"])
        toy = {"a": 3, "b": 5, "c": 1}
        self.assertEqual(nested_order(toy)[0], "b")
        self.assertEqual(least_lex_threshold(toy, 1, 6), ("a",))

    def test_joint_against_all_masks_on_small_shared_case(self):
        weights = ({"a": 4, "b": 0, "c": 3, "t": None, "z": 0},
                   {"a": 0, "b": 4, "c": 3, "t": 0, "z": 0})
        limits = (7, 4, 3, 0)
        frontier, results, obligatory = joint_search(weights, limits)
        self.assertEqual(obligatory, ("t",))
        self.assertIsNone(frontier[0][0].width)
        keys = sorted(weights[0])
        for limit in limits:
            feasible = []
            for mask in product((False, True), repeat=len(keys)):
                fixed = tuple(k for k, seen in zip(keys, mask, strict=True) if seen)
                if "t" not in fixed:
                    continue
                remaining = max(sum(row[key] for key in keys if key not in fixed) for row in weights)
                if remaining <= limit:
                    feasible.append((len(fixed), fixed, remaining))
            self.assertEqual((len(results[limit].keys), results[limit].keys, results[limit].width),
                             min(feasible))

    def test_joint_numeric_budgets_and_exclusion_proofs(self):
        band_counts = (5, 11, 11, 13, 13)
        open_counts = (11, 11, 11, 13, 13)
        predecessor = {"OPEN": ("+INF", "+INF", "+INF", 23750000, 23750000),
                       "BAND20": (11513300000, 1525250000, 1525250000, 23750000, 23750000)}
        for mode, counts in (("OPEN", open_counts), ("BAND20", band_counts)):
            rows = [r for r in self.tables["joint_budget.csv"] if r["mode"] == mode]
            self.assertEqual(tuple(r["min_records"] for r in rows), counts)
            self.assertEqual(tuple(r["best_max_width_one_fewer_micro"] for r in rows),
                             predecessor[mode])
            for row, limit in zip(rows, THRESHOLDS, strict=True):
                self.assertEqual(row["threshold_micro"], limit)
                self.assertLessEqual(max(row[f"width_{book}_micro"] for book in BOOKS), limit)
                self.assertEqual(row["records_saved_vs_separate"],
                                 row["independent_sum"] - row["min_records"])
        band = next(r for r in self.tables["joint_budget.csv"]
                    if r["mode"] == "BAND20" and r["threshold_micro"] == 10_000 * MICRO)
        self.assertEqual([self.records[key].symbol for key in band["fixed_keys"].split()],
                         ["FE", "KMB", "PAYX", "SYY", "WMT"])
        self.assertEqual(band["records_saved_vs_union"], 2)
        curve = [r for r in self.tables["joint_curve.csv"] if r["mode"] == "BAND20"]
        self.assertEqual([r["relevant_subsets_examined"] for r in curve],
                         [comb(13, n) for n in range(14)])

    def test_incompatible_quote_invalidates_only_band(self):
        records = dict(self.records)
        key = next(k for k, r in records.items()
                   if r.price and all(f.terms[k] == 0 for f in self.forms.values()))
        records[key] = replace(records[key], value=records[key].high + 1)
        tables, outside = calculate(records, self.forms)
        self.assertEqual(outside, [key])
        for rows in tables.values():
            self.assertTrue(all(r["status"] == "INCOMPATIBLE" for r in rows if r["mode"] == "BAND20"))
            self.assertTrue(all(r["status"] == "OK" for r in rows if r["mode"] == "OPEN"))
        band = [r for r in tables["joint_budget.csv"] if r["mode"] == "BAND20"]
        self.assertTrue(all(r["min_records"] == "" for r in band))

    def test_changed_input_stops_with_artifact(self):
        with TemporaryDirectory() as work:
            root = Path(work)
            changed = root / INPUTS[0]
            changed.parent.mkdir(parents=True)
            changed.write_bytes((ROOT / INPUTS[0]).read_bytes() + b"\n")
            out = root / "out"
            self.assertEqual(run(root, out), 2)
            self.assertEqual({p.name for p in out.iterdir()}, {"status.json", "output.sha256"})
            status = json.loads((out / "status.json").read_text(encoding="utf-8"))
            self.assertEqual((status["calculation"], status["actual_credit"]), ("STOP", "UNKNOWN"))
            self.assertIn("Хеш входа не совпал", status["reason"])

    def test_reproduces_bytes_and_keeps_scope(self):
        with TemporaryDirectory() as work:
            out = Path(work) / "out"
            self.assertEqual(run(ROOT, out), 0)
            reference = HERE / "output"
            self.assertEqual(sorted(p.name for p in out.iterdir()),
                             sorted(p.name for p in reference.iterdir()))
            for path in out.iterdir():
                self.assertEqual(path.read_bytes(), (reference / path.name).read_bytes(), path.name)
            status = json.loads((out / "status.json").read_text(encoding="utf-8"))
            self.assertEqual((status["calculation"], status["strict_transition_2020_03_02"],
                              status["cash_available"], status["annual_risk"]),
                             ("PASS", "STOP", "UNKNOWN", "UNKNOWN"))


if __name__ == "__main__":
    unittest.main()
