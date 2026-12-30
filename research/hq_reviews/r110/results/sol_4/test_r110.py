import csv
import importlib.util
import json
import sys
import tempfile
import unittest
from collections import defaultdict
from itertools import combinations
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from analysis import (
    SERIES_COUNTS, SUPPORT_FIELDS, TAPE_COUNTS, analyze_quotes, analyze_series, make_support, quote_index,
    selected_quote,
)
from quotes import bounds, price
from run import R110, read_rows, run

ROOT = HERE.parents[4]


def q(month: int = 0, cents: object = 100, **edits: object) -> dict[str, object]:
    row: dict[str, object] = dict(kind="Q", key="X00", month=month, published=month, rev=1, ticker="SYM",
               eligible=1, price=cents, mode=None, num=None, den=None, cash=None, complete=None)
    row.update(edits)
    return row


class ContractTests(unittest.TestCase):
    def test_exact_importlib_interface(self):
        spec = importlib.util.spec_from_file_location("r110_quotes", HERE / "quotes.py")
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertEqual(mod.price(q(eligible=0)), 100)
        self.assertEqual(mod.bounds(5, 2, 1, 3, j=2), (2, 3))

    def test_price_preserves_outside_value_and_does_not_mutate(self):
        record = q(7, 123, eligible=0)
        original = dict(record)
        self.assertEqual(price(record), 123)
        self.assertEqual(record, original)

    def test_prices_with_no_positive_value_map_to_none(self):
        for row in (None, q(cents=None), q(cents=0), q(cents=-100)):
            with self.subTest(row=row):
                self.assertIsNone(price(row))

    def test_structural_conflicts_raise_not_unknown(self):
        invalid: list[dict[str, object]] = [
            {"kind": "Q"}, q(kind="E"), q(cents=True), q(cents=100.0), q(eligible=False),
            q(eligible=2), q(month=4, published=3), q(rev=0), q(mode="LIVE"),
        ]
        for row in invalid:
            with self.subTest(row=row), self.assertRaisesRegex(ValueError, "^STOP"):
                price(row)

    def test_exhaustive_attainability_for_fixed_and_free_j(self):
        for f in range(8):
            for p in range(f + 1):
                universe, positive = range(f), set(range(p))
                for k in range(p + 1):
                    kept = set(range(k))
                    for c in range(f + 1):
                        possible = defaultdict(set)
                        for selection in combinations(universe, c):
                            group = set(selection)
                            possible[len(group & kept)].add(len(group & positive))
                        union = set().union(*possible.values())
                        self.assertEqual(bounds(f, k, f - p, c), (min(union), max(union)))
                        self.assertEqual(union, set(range(min(union), max(union) + 1)))
                        for j, values in possible.items():
                            self.assertEqual(bounds(f, k, f - p, c, j), (min(values), max(values)))
                            self.assertEqual(values, set(range(min(values), max(values) + 1)))

    def test_empty_missing_and_incompatible_cardinalities(self):
        self.assertEqual(bounds(0, 0, 0, 0), (0, 0))
        self.assertEqual(bounds(4, 0, 4, 2, 0), (0, 0))
        self.assertEqual(bounds(4, 4, 0, 2, 2), (2, 2))
        for args in ((None, 0, 0, 0), (4, None, 1, 2), (4, 0, None, 1), (4, 0, 1, None)):
            self.assertIsNone(bounds(*args))
        for args in ((4, 2, 3, 0), (4, 3, 1, 5), (4, 0, 5, 0), (4, 3, 0, 3, 1), (4, 2, 0, 2, 3),
                     (4, 0, 0, 1, False), (True, 0, 0, 0), (4, 0, 0, -1)):
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, "^STOP"):
                bounds(*args)


class TapeTests(unittest.TestCase):
    def test_price_lookup_checks_snapshot_cutoff_and_revision(self):
        index, _ = quote_index([q(1, 50, rev=2, published=3), q(1, 51)])
        self.assertEqual(price(selected_quote(index, "X00", 1, 1, 1)), 51)
        self.assertIsNone(selected_quote(index, "X00", 1, None, 1))
        with self.assertRaisesRegex(ValueError, "^STOP версия Q из будущего"):
            selected_quote(index, "X00", 1, 2, 2)
        with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
            selected_quote(index, "X00", 1, 3, 3)

    def test_prefix_equal_and_carry_uses_latest_available_version_of_earlier_month(self):
        prefix = [q(0, 140), q(1, 120), q(1, None, rev=2, published=2), q(2, 601, key="X01")]
        extended = [q(2, 130, published=4), q(1, 111, rev=3, published=3), *reversed(prefix)]
        versions = [dict(key="X00", end=2, asof=2, left=2, right=None)]
        normalized = [dict(key="X00", end=2, asof=2, p0=None, p1=None)]
        cut = analyze_quotes(prefix, versions, normalized)
        full = analyze_quotes(extended, versions, normalized)
        for name in ("quote_status", "quote_scenarios", "examples"):
            self.assertEqual(cut[name], full[name])
        for row in cut["examples"]:
            self.assertEqual((row["carry_month"], row["PRIOR_POSITIVE_TEST"]), (0, 140))

    def test_bad_version_link_and_wrong_normalized_quote_are_stops(self):
        tape = [q(0, 100), q(1, 110, eligible=0)]
        versions = [dict(key="X00", end=1, asof=1, left=1, right=1)]
        normalized = [dict(key="X00", end=1, asof=1, p0=100, p1=None)]
        with self.assertRaisesRegex(ValueError, "^STOP normalized"):
            analyze_quotes(tape, versions, normalized)
        with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
            analyze_quotes(tape, versions, [])
        with self.assertRaisesRegex(ValueError, "^STOP дубликат"):
            quote_index(tape + tape[:1])


class PublishedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        base = ROOT / R110 / "shared"
        cls.series = list(read_rows(base / "series.csv", ("t", *SERIES_COUNTS)))
        cls.archive = analyze_series(cls.series)
        cls.test = analyze_quotes(
            read_rows(base / "tape.csv.gz", TAPE_COUNTS),
            read_rows(base / "versions.csv.gz", ("end", "asof", "left", "right")),
            read_rows(base / "normalized.csv.gz", ("end", "asof", "p0", "p1")),
        )

    def test_archive_aggregates_and_right_edge(self):
        rows = self.archive["support"]
        self.assertEqual(len(rows), 600)
        self.assertEqual(tuple(rows[-1]), SUPPORT_FIELDS)
        self.assertEqual(tuple(rows[-1].values()), (599, 3371, None, None, None, None, None))
        results = self.archive["archive"]
        self.assertEqual([r["positive_outside_k_observed"] for r in results], [4124, 7249, 8315, 10228])
        self.assertEqual([r["exit_positive_observed"] for r in results], [81, 99, 101, 104])
        examples = {(row["t"], row["c"], row["scenario"]): row for row in self.archive["bounds_by_signal"]}
        row = examples[193, 2000, "FREE"]
        self.assertEqual((row["positive_lower"], row["positive_upper"], row["wrong_positive_upper"]), (1986, 2000, 1968))
        self.assertEqual(examples[599, 8, "FREE"]["reason"], "RIGHT_EDGE")

    def test_size_cap_separate_from_price_bounds_and_wrong_p(self):
        rows = {(r["years"], r["c"], r["scenario"]): r for r in self.archive["windows"]}
        self.assertEqual([rows[n, 2000, "FREE"]["short_width_pairs"] for n in (25, 35, 40, 50)], [0, 71, 131, 251])
        self.assertEqual(rows[25, 500, "FREE"]["max_missing_observed"], 53)
        self.assertEqual(rows[25, 500, "MAX"]["possible_loss_dates"], 0)
        self.assertEqual(rows[25, 500, "MIN"]["certain_loss_dates"], 299)
        self.assertEqual(rows[50, 2000, "FREE"]["wrong_denies_full_possible_dates"], 2)

    def test_unknown_does_not_erase_calendar_or_form_outcome(self):
        rows = [dict(row) for row in self.series]
        rows[10].update(status="UNKNOWN", f=None, k=None, no_next=None, exit_positive=None)
        rows[9].update(k=None, no_next=None, exit_positive=None)
        block = make_support(rows)
        self.assertIsNone(block[9]["positive"])
        self.assertIsNone(block[10]["f"])
        self.assertEqual(block[11], self.archive["support"][11])
        with self.assertRaisesRegex(ValueError, "^STOP"):
            make_support([*rows[:9], self.series[9], *rows[10:]])

    def test_all_published_normalized_values_and_diagnostic_aging(self):
        audit = self.test["quote_audit"]
        self.assertEqual((audit["snapshots_checked"], audit["normalized_prices_checked"]), (43056, 86112))
        self.assertEqual((audit["normalized_mismatches"], audit["max_carry_age"]), (0, 418))
        self.assertEqual(audit["initial_to_latest"]["gained_both"], 6)
        runs = {r["scenario"]: r for r in self.test["quote_scenarios"] if r["asof_lag"] == "ALL"}
        self.assertEqual([runs[s]["both_known"] for s in ("STRICT", "ABS_NEGATIVE_TEST", "PRIOR_POSITIVE_TEST",
                                                        "DROP_OUTSIDE_TEST")], [33243, 33285, 36954, 32846])
        self.assertEqual(runs["DROP_OUTSIDE_TEST"]["removed_endpoints"], 775)

    def test_public_artifacts_serialize_the_right_edge_as_blank(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "output"
            run(ROOT, out)
            with (out / "support.csv").open(newline="", encoding="utf-8") as file:
                reader = csv.DictReader(file)
                self.assertEqual(tuple(reader.fieldnames or ()), SUPPORT_FIELDS)
                rows = list(reader)
            self.assertEqual(len(rows), 600)
            self.assertEqual(rows[-1]["positive"], "")
            report = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(report["archive_next_at_final_signal"], "UNKNOWN")
            self.assertEqual(report["market_run"], "STOP")
            self.assertEqual(len(list(out.iterdir())), 9)
