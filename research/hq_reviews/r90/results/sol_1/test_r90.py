"""Авторские проверки состава, тождества и общих неизвестных исходов"""

from collections import Counter
from dataclasses import replace
from fractions import Fraction as Q
from itertools import combinations
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from attribution import PAIRS, analyze, delete_issue, grouped_terms, linear, selection_value
from inputs import ISSUES, MANIFEST, MODELS, Account, InputError, Position, load, make_period
from report import composition_example
from tables import aggregate, all_tables, bp, decimal, deletions, order_counts


ROOT = Path(__file__).resolve().parents[5]
SYNTHETIC_KEY = ("2021", 1, "2020-12-31", "2021-01-04", "2021-02-01")


def issue(ordinal: int, outcome: Q | None, quantities: tuple[int, int, int] = (0, 0, 0)) -> Position:
    return Position(ordinal, f"SYN_{ordinal:02}", False, Q(100), 100 * (1 + outcome) if outcome is not None else Q(110),
                    Q(0) if outcome is not None else None, outcome,
                    "CONDITIONAL" if outcome is not None else "UNKNOWN", "" if outcome is not None else "2021-01-20",
                    quantities)


def synthetic_returns(unknown: tuple[int, ...] = ()) -> tuple[Position, ...]:
    return tuple(issue(i, None if i in unknown else Q(i - 8, 100)) for i in range(1, ISSUES + 1))


class FormulaTests(unittest.TestCase):
    def test_pair_identity_matches_centered_weights(self):
        rows = synthetic_returns()
        differences = [Q(i * i - 4, 10_000) for i in range(ISSUES)]
        coefficients, terms = grouped_terms(differences, rows, tuple(range(ISSUES)))
        center = sum(differences, start=Q(0)) / ISSUES
        self.assertEqual(coefficients, tuple(d - center for d in differences))
        value = linear(coefficients, rows).value
        returns = [row.outcome for row in rows if row.outcome is not None]
        self.assertEqual(value, sum((d * (r - sum(returns) / ISSUES)
                                     for d, r in zip(differences, returns, strict=True)), start=Q(0)))
        self.assertEqual(value, sum((term.contribution for term in terms if term.contribution is not None), start=Q(0)))

    def test_group_before_marking_unknown(self):
        rows = synthetic_returns((1,))
        differences = [Q(1, 16), Q(15, 16), *[Q(0)] * 14]
        coefficients, terms = grouped_terms(differences, rows, tuple(range(ISSUES)))
        self.assertEqual(coefficients[0], 0)
        self.assertTrue(any(term.first == 0 and term.gap_d and term.contribution is None for term in terms))
        result = linear(coefficients, rows)
        self.assertIsNotNone(result.value)
        self.assertEqual((result.low, result.high), (result.value, result.value))

    def test_zero_weight_does_not_remove_the_centered_coefficient(self):
        rows = synthetic_returns((1,))
        differences = [Q(0), Q(1, 10), *[Q(0)] * 14]
        coefficients, _ = grouped_terms(differences, rows, tuple(range(ISSUES)))
        self.assertEqual(coefficients[0], Q(-1, 160))
        self.assertIsNotNone(linear(differences, rows).value)
        result = linear(coefficients, rows)
        self.assertEqual(result.reason, "RETURN_UNKNOWN")
        self.assertIsNone(result.value)
        self.assertIsNone(result.low)
        self.assertIsNotNone(result.high)

    def test_bounds_and_return_object(self):
        rows = synthetic_returns((1, 2))
        pos = linear((Q(1, 2), *[Q(0)] * 15), rows)
        neg = linear((Q(-1, 2), *[Q(0)] * 15), rows)
        mixed = linear((Q(1, 2), Q(-1, 2), *[Q(0)] * 14), rows)
        self.assertEqual((pos.low, pos.high), (Q(-1, 2), None))
        self.assertEqual((neg.low, neg.high), (None, Q(1, 2)))
        self.assertEqual((mixed.low, mixed.high, mixed.domain), (None, None, True))
        unanchored = linear((Q(1, 2), *[Q(0)] * 15), (replace(rows[0], exit_cents=None), *rows[1:]))
        self.assertEqual((unanchored.reason, unanchored.domain), ("RETURN_DOMAIN_UNKNOWN", False))

    def test_equal_quantity_per_nav_cancels_missing_entry_price(self):
        rows = synthetic_returns((1,))
        books = [Account("H", Q(1000), Q(1000), Q(0), 1, 20),
                 Account("B", Q(2000), Q(2000), Q(0), 1, 20),
                 Account("M", Q(1000), Q(1000), Q(0), 0, 20)]
        positions = [replace(rows[0], entry_cents=None, quantities=(10, 20, 0)), *rows[1:]]
        one = analyze([make_period(SYNTHETIC_KEY, books, positions)])[0]
        bh = one.comparisons[0]
        self.assertIsNone(one.books[0].stock_share)
        self.assertIsNone(one.books[1].stock_share)
        self.assertEqual((bh.difference[0], bh.share_gap, bh.selection.value, bh.projection.value), (0, 0, 0, 0))

    def test_same_return_has_no_selection_contrast(self):
        rows = tuple(issue(i, Q(1, 30)) for i in range(1, ISSUES + 1))
        weights = (None, *[Q(1, 100)] * 15)
        keep = tuple(range(ISSUES))
        coefficients, terms = grouped_terms(weights, rows, keep)
        self.assertTrue(all(term.contribution == 0 for term in terms))
        self.assertEqual(selection_value(coefficients, rows, keep).value, 0)

    def test_drop_issue_keeps_original_divisor(self):
        rows = synthetic_returns()
        difference = tuple(Q(i, 100) for i in range(ISSUES))
        retained = tuple(i for i in range(ISSUES) if i != 3)
        coefficients, _ = grouped_terms(difference, rows, retained, save_terms=False)
        result = linear(coefficients, rows).value
        expected = Q(0)
        for i, j in combinations(retained, 2):
            ri, rj = rows[i].outcome, rows[j].outcome
            assert ri is not None and rj is not None
            expected += (difference[i] - difference[j]) * (ri - rj) / ISSUES
        self.assertEqual(result, expected)
        self.assertNotEqual(result, expected * ISSUES / (ISSUES - 1))

    def test_missing_even_zero_quantity_row_stops(self):
        books = [Account(model, Q(1000), Q(1000), Q(0), 0, 20) for model in MODELS]
        rows = list(synthetic_returns())
        with self.assertRaisesRegex(InputError, "16 однозначных"):
            make_period(SYNTHETIC_KEY, books, rows[1:])
        rows[-1] = replace(rows[-1], security_id=rows[0].security_id)
        with self.assertRaisesRegex(InputError, "16 однозначных"):
            make_period(SYNTHETIC_KEY, books, rows)

    def test_missing_manifest_records_stop(self):
        with TemporaryDirectory() as temp:
            output = Path(temp) / "output"
            command = [sys.executable, "-I", "-B", str(Path(__file__).with_name("run.py").resolve()), temp, str(output)]
            process = subprocess.run(command, capture_output=True, text=True, check=False)
            self.assertEqual(process.returncode, 1)
            saved = json.loads((output / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual((saved["status"], saved["source"]), ("STOP", str(MANIFEST)))


class ProjectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.periods, cls.hashes = load(ROOT)
        cls.studies = analyze(cls.periods)
        cls.removed = deletions(cls.studies)
        cls.accounts, cls.pairs = aggregate(cls.studies, cls.removed)

    def test_projection_coverage_and_original_statuses(self):
        self.assertEqual((len(self.periods), sum(len(p.accounts) for p in self.periods)), (33, 99))
        self.assertEqual(Counter(row.status for period in self.periods for row in period.positions),
                         {"CONDITIONAL": 514, "UNKNOWN": 14})
        self.assertEqual(sum(row.selection.value is not None for study in self.studies for row in study.comparisons), 63)
        self.assertEqual(sum(row.selection.value is None and row.selection.certain_sign is not None
                             for study in self.studies for row in study.comparisons), 5)

    def test_composition_similarity_and_money_distance(self):
        row = next(item for item in self.pairs if item["year"] == "ALL" and item["pair"] == "H-M")
        self.assertEqual(row["same_support"], 18)
        self.assertEqual(row["mean_allocation_tv"], "0.069708051")
        peak = composition_example(self.studies)
        self.assertEqual(peak.period.key[2], "2019-10-31")
        self.assertEqual(decimal(peak.comparisons[1].allocation_tv), "0.125904549")

    def test_manual_real_pair_and_majority_counterexample(self):
        sample = next(row for row in self.studies if row.period.key[2] == "2021-01-29")
        result = sample.comparisons[0]
        positions = sample.period.positions
        issues = {x.security_id: x for x in positions}
        a = issues["CUSIP.68389X105"]
        b = issues["CUSIP.713448108"]
        assert a.entry_cents is not None and b.entry_cents is not None
        assert a.outcome is not None and b.outcome is not None
        d_a = (a.quantities[1] / result.first.account.nav_start - a.quantities[0] / result.second.account.nav_start) * a.entry_cents / 100
        d_b = (b.quantities[1] / result.first.account.nav_start - b.quantities[0] / result.second.account.nav_start) * b.entry_cents / 100
        term = next(row for row in result.terms if positions[row.first] == a and positions[row.second] == b)
        self.assertEqual(term.contribution, (d_a - d_b) * (a.outcome - b.outcome) / 16)
        counts = order_counts(result)
        self.assertEqual((counts.known, counts.strict, counts.correct), (120, 119, 60))
        self.assertEqual(bp(result.selection.value), "-42.730404201")

    def test_first_incomplete_preserves_projection_and_unknown_selection(self):
        first = self.studies[1]
        result = first.comparisons[1]
        self.assertEqual(first.period.key[2], "2019-01-31")
        ordinal = next(i for i, row in enumerate(first.period.positions) if row.outcome is None)
        self.assertEqual(result.difference[ordinal], 0)
        self.assertLess(result.coefficients[ordinal], 0)
        self.assertIsNotNone(result.projection.value)
        self.assertIsNone(result.selection.value)
        self.assertIsNone(result.selection.low)
        self.assertEqual(bp(result.selection.high), "40.724872021")

    def test_drop_all_incident_pairs_on_real_rows(self):
        case = self.studies[0]
        comp = case.comparisons[0]
        hole = next(i for i, row in enumerate(case.period.positions) if row.security_id == "CUSIP.25746U109")
        keep = [term.contribution for term in comp.terms if hole not in (term.first, term.second)]
        self.assertEqual(len(keep), 105)
        dropped = delete_issue(comp, case.period.positions, hole)
        self.assertEqual(dropped.value, sum((value for value in keep if value is not None), start=Q(0)))
        self.assertEqual(bp(dropped.value), "8.369886449")
        self.assertEqual(sum(row.sign_change == "REVERSED" for row in self.removed), 61)

    def test_contract_counts_and_complete_keys(self):
        outputs = {"order": (99, 6), "weights": (1584, 7), "concentration": (99, 6), "composition": (99, 6),
                   "pair_terms": (11880, 8), "coefficients": (1584, 7), "delete_issue": (1584, 7),
                   "account_summary": (12, 2), "pair_summary": (12, 2)}
        for name, columns, records in all_tables(self.studies, self.removed, self.accounts, self.pairs):
            with self.subTest(name=name):
                rows = list(records)
                count, prefix = outputs[name]
                self.assertEqual(len(rows), count)
                self.assertEqual(len({row[:prefix] for row in rows}), count)
                self.assertTrue(all(len(row) == len(columns) for row in rows))
                if name == "order":
                    self.assertEqual(columns[6:11], ("pairs", "known_pairs", "strict_pairs", "correct_pairs", "selection_pairs"))
                    self.assertEqual([row[5] for row in rows[:3]], list(PAIRS))


if __name__ == "__main__":
    unittest.main()
