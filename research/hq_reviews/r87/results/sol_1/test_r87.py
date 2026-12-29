"""Авторские проверки диапазонов, направлений и привязки данных R87"""

from collections import Counter
from fractions import Fraction as Q
from itertools import product
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from bounds import (ISSUE_CAP, TOTAL_CAP, Case, Move, analyze, dollars, extreme_move, price_bounds,
                    relative_bp, support)
from inputs import KEY_FIELDS, MANIFEST, PRIORITY_FILE, InputError, positive_cents, read_inputs, read_rows
from report import csv_tables, decimal, summary


ROOT = Path(__file__).resolve().parents[5]


def case(number: int, previous: int = 100, **prices: int) -> Case:
    return Case(("2021", "2021-11-30", "2021-12-09", f"SYN_{number:02}"), number, "UNKNOWN",
                {"PREV": Q(previous), **{method: Q(price) for method, price in prices.items()}})


class FormulaTests(unittest.TestCase):
    def test_denominator_and_dollars(self):
        self.assertEqual(relative_bp(Q(105), Q(100)), 500)
        self.assertEqual(relative_bp(Q(195), Q(200)), -250)
        self.assertEqual(dollars(ISSUE_CAP * relative_bp(Q(105), Q(100))), 500)

    def test_one_issue_and_excluding_candidate(self):
        single = case(1, CANDIDATE=90, MED5=102, MEAN5=99)
        full = extreme_move(single, True)
        reduced = extreme_move(single, False)
        self.assertEqual((full.before, full.after, full.issue_bp), ("CANDIDATE", "MED5", 1200))
        self.assertEqual((reduced.before, reduced.after, reduced.issue_bp), ("MEAN5", "MED5", 300))
        result = price_bounds((single,), True)
        self.assertEqual((result.common.bp, result.independent.bp), (120, 120))

    def test_choice_by_issue_preserves_opposite_signs(self):
        pair = (case(1, CANDIDATE=85), case(2, CANDIDATE=105))
        result = price_bounds(pair, True)
        self.assertEqual((result.common.bp, result.independent.bp), (150, 200))
        self.assertEqual([term.move.issue_bp for term in result.common.terms], [1500, -500])
        self.assertEqual([term.weight for term in result.common.terms], [Q(1, 10), 0])
        self.assertEqual([term.contribution_bp for term in result.independent.terms], [150, 50])
        self.assertEqual((result.pairs[0].forward.bp, result.pairs[0].reverse.bp), (150, 50))

    def test_common_method_needs_every_issue(self):
        pair = (case(1, CANDIDATE=100, PEERS=120), case(2, CANDIDATE=100, MED5=87))
        result = price_bounds(pair, True)
        self.assertEqual(result.common_methods, ("CANDIDATE", "PREV"))
        self.assertEqual((result.common.bp, result.independent.bp), (0, 330))
        no_candidate = price_bounds(pair, False)
        self.assertEqual(no_candidate.common_methods, ("PREV",))
        self.assertEqual(no_candidate.common.bp, 0)
        self.assertEqual(no_candidate.independent.bp, 330)

    def test_eight_largest_under_shared_limit(self):
        samples = [case(i, PEERS=101 + i) for i in range(10)]
        moves = [Move(sample, "PREV", "PEERS") for sample in samples]
        witness = support(moves)
        self.assertEqual([term.weight for term in witness.terms], [0, 0] + [ISSUE_CAP] * 8)
        self.assertEqual(sum(term.weight for term in witness.terms), TOTAL_CAP)
        self.assertEqual(witness.bp, 520)
        vertices = (weights for weights in product((Q(0), ISSUE_CAP), repeat=len(samples))
                    if sum(weights) <= TOTAL_CAP)
        exact = max(sum(weight * move.issue_bp for weight, move in zip(weights, moves, strict=True))
                    for weights in vertices)
        self.assertEqual(witness.bp, exact)

    def test_equal_prices_and_no_candidate_gain(self):
        rows = (case(1, CANDIDATE=100, PEERS=100), case(2, CANDIDATE=100, MED5=100))
        for result in analyze(tuple(reversed(rows)))[0].variants():
            self.assertEqual((result.common.bp, result.independent.bp), (0, 0))
            self.assertTrue(all(term.weight == 0 for term in result.independent.terms))

    def test_input_price_and_outward_display(self):
        key = case(1).key
        self.assertEqual(positive_cents("2924.136809", key, "PEERS"), Q(2_924_136_809, 1_000_000))
        for invalid in ("0", "-1", "7/3", "NaN"):
            with self.subTest(invalid=invalid), self.assertRaises(InputError):
                positive_cents(invalid, key, "PEERS")
        self.assertEqual(decimal(Q(1, 3), upper=True), "0.333334")
        self.assertEqual(decimal(Q(1, 3)), "0.333333")

    def test_duplicate_key_cannot_expand_join(self):
        raw = b"year,signal,date,security_id\n2021,2021-11-30,2021-12-09,SYN\n2021,2021-11-30,2021-12-09,SYN\n"
        with self.assertRaisesRegex(InputError, "повтор ключа"):
            read_rows(raw, KEY_FIELDS, PRIORITY_FILE)

    def test_missing_manifest_records_stop(self):
        with TemporaryDirectory() as temp:
            output = Path(temp) / "output"
            script = Path(__file__).with_name("run.py").resolve()
            check = subprocess.run([sys.executable, "-I", "-B", str(script), temp, str(output)],
                                   check=False, capture_output=True, text=True)
            self.assertEqual(check.returncode, 1)
            self.assertIn("STOP", check.stderr)
            saved = json.loads((output / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual((saved["status"], saved["source"]), ("STOP", str(MANIFEST)))


class PinnedDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases, cls.hashes = read_inputs(ROOT)
        cls.days = analyze(cls.cases)

    def test_coverage_and_original_statuses(self):
        self.assertEqual((len(self.cases), len(self.days)), (20, 19))
        self.assertEqual(Counter(row.price_status for row in self.cases), {"UNKNOWN": 16, "CASH_ONLY": 4})
        self.assertEqual(sum(row.ordinal is None for row in self.cases), 3)
        self.assertEqual(Counter(method for row in self.cases for method in ("MEAN5", "MED5") if method not in row.prices),
                         {"MEAN5": 2, "MED5": 2})
        self.assertEqual(analyze(tuple(reversed(self.cases))), self.days)

    def test_paired_date_exact_attainment(self):
        day = next(day for day in self.days if day.key[2] == "2021-12-09")
        lengths = (Q("64.136809"), Q("135"), Q("32.136809"), Q("38.600000"))
        one_full, two_full, one_reduced, two_reduced = (
            1000 * length / base for length, base in zip(lengths, (2917, 13715, 2917, 13715), strict=True)
        )
        self.assertEqual(day.full.common.bp, one_full)
        self.assertEqual(day.full.independent.bp, one_full + two_full)
        self.assertEqual(day.without_candidate.common.bp, one_reduced)
        self.assertEqual(day.without_candidate.independent.bp, one_reduced + two_reduced)
        common_terms = day.full.common.terms
        self.assertEqual([(t.move.before, t.move.after, t.weight) for t in common_terms],
                         [("CANDIDATE", "PEERS", Q(1, 10)), ("CANDIDATE", "PEERS", Q(0))])
        self.assertLess(common_terms[1].move.issue_bp, 0)

    def test_daily_bounds_and_their_reductions(self):
        payload = summary(self.cases, self.days, self.hashes)
        self.assertEqual(payload["independently_verified_close"], "UNKNOWN")
        self.assertEqual(payload["market_use"], "STOP")
        self.assertEqual(payload["days_both_bounds_decrease_without_candidate"], 13)
        for day in self.days:
            self.assertGreaterEqual(day.full.common.bp, day.without_candidate.common.bp)
            self.assertGreaterEqual(day.full.independent.bp, day.without_candidate.independent.bp)
            for result in day.variants():
                self.assertGreaterEqual(result.independent.bp, result.common.bp)
        all_dates = payload["cohorts"]["ALL"]["maxima"]
        self.assertEqual([all_dates[key]["date"] for key in ("ALL/COMMON", "ALL/INDEPENDENT",
                                                            "WITHOUT_CANDIDATE/COMMON",
                                                            "WITHOUT_CANDIDATE/INDEPENDENT")],
                         ["2021-04-08", "2021-12-09", "2021-12-02", "2021-12-09"])
        unknown = payload["cohorts"]["UNKNOWN"]["maxima"]
        self.assertEqual(unknown["ALL/COMMON"]["bp_exact"], str(Q(93_000, 3093)))
        self.assertEqual(unknown["WITHOUT_CANDIDATE/INDEPENDENT"]["date"], "2019-08-28")

    def test_outputs_match_contract_counts_and_sort(self):
        expected = {"orientations": (100, 5), "ranges": (20, 4), "bounds": (19, 3),
                    "common_pairs": (280, 6), "witnesses": (80, 6)}
        for name, columns, items in csv_tables(self.cases, self.days):
            with self.subTest(name=name):
                count, key_length = expected[name]
                rows = list(items)
                self.assertEqual(len(rows), count)
                self.assertTrue(all(len(row) == len(columns) for row in rows))
                keys = [row[:key_length] for row in rows]
                self.assertEqual(keys, sorted(set(keys)))
                if name == "bounds":
                    self.assertEqual(columns[3:7], ("common_bp", "independent_bp", "common_without_candidate_bp",
                                                    "independent_without_candidate_bp"))
                if name == "ranges":
                    self.assertEqual(columns[4:8], ("low_cents", "high_cents", "low_without_candidate",
                                                    "high_without_candidate"))


if __name__ == "__main__":
    unittest.main()
