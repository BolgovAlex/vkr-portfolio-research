import csv
import importlib.util
import json
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from typing import cast

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from analysis import SCOPES, WINDOWS, analyze, route
from api import revisit
from run import R114, build, run, summarize

ROOT = HERE.parents[4]


class NewBranchTests(unittest.TestCase):
    def test_importlib_with_return_during_partial_followup(self):
        spec = importlib.util.spec_from_file_location("r114_api", HERE / "api.py")
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        row = {"follow": "4", "next_positive": "4"}
        self.assertEqual([mod.revisit(row, d) for d in (1, 5, 21)], ["NOT_SEEN", "RETURNED", "RETURNED"])
        self.assertEqual(row, {"follow": "4", "next_positive": "4"})

    def test_incomplete_followup_only_censors_unresolved_horizons(self):
        row = {"follow": "5", "next_positive": "none"}
        self.assertEqual([revisit(row, d) for d in (1, 5, 21)], ["NOT_SEEN", "NOT_SEEN", "CENSORED"])

    def test_rejects_malformed_rows_and_horizons(self):
        for row in (None, {}, {"follow": "22", "next_positive": "none"},
                    {"follow": "0", "next_positive": "1"}, {"follow": "1", "next_positive": "0"},
                    {"follow": "5", "next_positive": "6"}, {"follow": 5, "next_positive": "none"},
                    {"follow": "5", "next_positive": ""}, {"follow": "-1", "next_positive": "none"},
                    {"follow": "3.5", "next_positive": "1"}):
            with self.subTest(row=row), self.assertRaisesRegex(ValueError, "^STOP"):
                revisit(row, 5)
        for horizon in (0, 7, True, 1.0, "5"):
            with self.subTest(horizon=horizon), self.assertRaisesRegex(ValueError, "^STOP"):
                revisit({"follow": "5", "next_positive": "4"}, cast(int, horizon))

    def test_routes_unobserved_branches_by_evidence(self):
        self.assertEqual(route("absent", "RETURNED"), ("TRADES", "OBSERVED_RETURN_AFTER_ABSENCE"))
        self.assertEqual(route("unknown", "NOT_SEEN"), ("ISSUE_REVIEW", "MISSING_CODES"))
        with self.assertRaisesRegex(ValueError, "^STOP"):
            route("absent", "TIMED_OUT")


class PublishedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables = build(ROOT)
        cls.summary = summarize(cls.tables, ROOT)
        cls.rates = {(r["window"], r["cohort"], r["price"], r["horizon_sessions"]): r
                     for r in cls.tables["returns"]}

    def test_original_and_added_counts_at_all_three_horizons(self):
        old, december, full = WINDOWS
        self.assertEqual(self.tables["months_with_gaps"], 300)
        self.assertEqual(len(self.rates), 135)
        for horizon, count in zip((1, 5, 21), (276, 294, 303), strict=True):
            with self.subTest(horizon=horizon):
                prepared = self.rates[old, "all", "all", horizon]
                added = self.rates[december, "all", "all", horizon]
                combined = self.rates[full, "all", "all", horizon]
                self.assertEqual((prepared["pairs"], prepared["returned"], prepared["full_follow_pairs"]),
                                 (6512, count, 6512))
                self.assertEqual((added["pairs"], added["returned"], added["not_seen"], added["censored"]),
                                 (13, 0, 0, 13))
                self.assertIsNone(added["returned_rate_known_verdicts"])
                self.assertEqual((added["lower_rate"], added["upper_rate"]), (0, 1))
                self.assertEqual((combined["lower_rate"], combined["upper_rate"]),
                                 (Fraction(count, 6525), Fraction(count + 13, 6525)))

    def test_subgroups_and_quote_followup(self):
        old, december, full = WINDOWS
        for scope, before, add, returned in (("p60", 3420, 9, 46), ("q60", 4382, 10, 176)):
            prepared = self.rates[old, scope, "all", 21]
            combined = self.rates[full, scope, "all", 21]
            self.assertEqual((prepared["pairs"], prepared["returned"]), (before, returned))
            self.assertEqual(self.rates[december, scope, "all", 21]["censored"], add)
            self.assertEqual((combined["lower_rate"], combined["upper_rate"]),
                             (Fraction(returned, before + add), Fraction(returned + add, before + add)))
        self.assertEqual(self.rates[full, "all", "quote", 21]["lower_rate"], Fraction(281, 293))
        self.assertEqual(self.rates[full, "all", "blank", 21]["lower_rate"], Fraction(22, 581))
        missing = self.rates[full, "all", "absent", 21]
        self.assertEqual((missing["returned"], missing["not_seen"], missing["upper_rate"]), (0, 5638, Fraction(13, 5651)))
        empty = self.rates[full, "all", "zero", 21]
        self.assertEqual((empty["pairs"], empty["reason"], empty["lower_rate"]), (0, "EMPTY_GROUP", None))

    def test_growth_uses_first_return_and_fixed_denominator(self):
        results = {(r["window"], r["cohort"], r["price"], r["from_sessions"]): r for r in self.tables["increments"]}
        old, _, full = WINDOWS
        for earlier, gain in ((1, 18), (5, 9)):
            self.assertEqual(results[old, "all", "all", earlier]["confirmed_added"], gain)
            combined = results[full, "all", "all", earlier]
            self.assertEqual(combined["lower_gain"], Fraction(gain, 6525))
            self.assertEqual(combined["upper_gain"], Fraction(gain + 13, 6525))
        self.assertEqual(results[old, "all", "quote", 5]["confirmed_added"], 1)
        self.assertEqual(results[old, "all", "blank", 5]["confirmed_added"], 8)

    def test_within_month_and_route_counts_are_partitioned(self):
        full = WINDOWS[-1]
        context = {(r["window"], r["cohort"], r["price"]): r for r in self.tables["month_context"]}
        self.assertEqual((context[full, "all", "all"]["no_positive_in_month"],
                          context[full, "all", "all"]["positive_in_month"]), (814, 5711))
        self.assertEqual(context[full, "all", "quote"]["complete_quoted_month"], 292)
        routes = {(r["window"], r["cohort"]): r for r in self.tables["route_totals"]}
        self.assertEqual([routes[full, "all"][ch] for ch in ("TRADES", "ISSUE_REVIEW", "UNKNOWN")], [619, 5893, 13])
        for win in WINDOWS:
            for scope in SCOPES:
                r = routes[win, scope]
                self.assertEqual(sum(r[ch] for ch in ("TRADES", "ISSUE_REVIEW", "UNKNOWN")),
                                 context[win, scope, "all"]["pairs"])

    def test_unavailable_history_flag_is_reported_separately(self):
        with (ROOT / R114 / "shared/gaps.csv").open("r", encoding="utf-8", newline="") as file:
            known = next(row for row in csv.DictReader(file) if row["month"] == "1997-01" and row["p60"] == "1")
        tables = analyze([dict(known, p60="")])
        self.assertEqual(tables["history_flag_unknown"][0]["p60"], int(known["n"]))
        self.assertEqual(tables["history_flag_unknown"][0]["q60"], 0)

    def test_public_artifacts_preserve_blank_rate_and_explicit_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "output"
            run(ROOT, out)
            with (out / "returns.csv").open(encoding="utf-8", newline="") as file:
                rows = list(csv.DictReader(file))
            edge = next(r for r in rows if (r["window"], r["cohort"], r["price"], r["horizon_sessions"]) ==
                        ("2021-12", "all", "all", "21"))
            self.assertEqual((edge["returned_rate_known_verdicts"], edge["censored"], edge["status"]), ("", "13", "CENSORED"))
            summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual((summary["market_run"], summary["price_at_missing_closing"]), ("STOP", "UNKNOWN"))
            self.assertEqual(len(list(out.iterdir())), 8)
