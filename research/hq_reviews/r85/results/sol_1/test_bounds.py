"""Авторские проверки формулы, точного знака и изоляции входа R85"""

from copy import deepcopy
from fractions import Fraction as F
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parent))

from bounds import (A_MIN, CAP, FEE, GAMMA, K, MODES, ROOT, TOTAL, VARIANTS, ZERO, analyze, decompose,
                    feed, gross_lower, moments, strict_status, supports)
from report import KEY, index, summarize, synthetic_examples
from run import R81, checked_windows, data_report, read_json, signal_query


class FormulaTests(unittest.TestCase):
    def test_support_uses_eight_positive_coefficients_and_excludes_column(self):
        values = list(map(F, range(-3, 13)))
        bounds = supports(values)
        self.assertEqual(bounds["BOX"][-1], F(sum(range(4, 12)), 10))
        self.assertEqual(bounds["TOTAL"][-1], TOTAL * 11)
        self.assertEqual(bounds["BOX"][0], F(sum(range(5, 13)), 10))
        self.assertEqual(supports([F(-1)] * 16), {"BOX": [0] * 16, "TOTAL": [0] * 16})

    def test_exact_covariance_uses_population_mass(self):
        rows = [tuple([F(1, 4), F(-1, 4), *([ZERO] * 14)])] * 30 + [
            tuple([F(-1, 4), F(1, 4), *([ZERO] * 14)])] * 30
        mean, cov = moments(rows)
        self.assertEqual(mean, [ZERO] * 16)
        self.assertEqual(cov[0][:3], [F(1, 16), F(-1, 16), ZERO])
        self.assertEqual(cov[1][:3], [F(-1, 16), F(1, 16), ZERO])
        values, _ = decompose(rows)
        for variant, expected in (("BOX", CAP * F(1, 16)), ("TOTAL", TOTAL * F(1, 16))):
            term = values[variant][0]
            self.assertEqual(term["covariance_support"], expected)
            self.assertEqual(term["covariance_term"], GAMMA * expected)
            self.assertEqual(term["capital_term"], K * term["capital_derivative_bound"])
            self.assertEqual(term["upper"], term["mean"] + term["covariance_term"] + term["capital_term"])

    def test_strict_sign_requires_both_interpolations_below_zero(self):
        tiny = F(1, 2**400)
        for first, second, want in ((-tiny, -tiny, "STRICT"), (-tiny, ZERO, "UNKNOWN"),
                                    (-tiny, tiny, "UNKNOWN"), (None, -tiny, "UNKNOWN")):
            with self.subTest(first=first, second=second):
                self.assertEqual(strict_status(first, second), want)

    def test_floor_checks_focal_column_too(self):
        rows = [tuple([-F(1), *([ZERO] * 15)])] * 60
        terms, floor = decompose(rows)
        self.assertEqual(floor["floor_proven"], 1)
        self.assertEqual(F(floor["gross_lower"]), A_MIN / 5)
        self.assertEqual(gross_lower(F(-1)), F(24_979, 125_000))
        self.assertEqual(terms["BOX"][0]["variance_bound"], 0)
        changed = [tuple([-F(2), *([ZERO] * 15)])] * 60
        terms, floor = decompose(changed)
        self.assertEqual(floor["floor_proven"], 0)
        self.assertTrue(all(term["upper"] is None for group in terms.values() for term in group))

    def test_fixed_comparison_is_bounded_for_both_capital_directions(self):
        h = F(3, 10)
        mu = -F(1, 1000)
        rows = [tuple([mu + h, -h, *([ZERO] * 14)])] * 30 + [
            tuple([mu - h, h, *([ZERO] * 14)])] * 30
        terms, _ = decompose(rows)

        def objective(a, first, second):
            gross = [a * (1 + first * row[0] + second * row[1]) for row in rows]
            mean = sum(gross) / 60
            variance = sum((x - mean)**2 for x in gross) / 60
            return mean - F(GAMMA, 2) * variance

        for a, reduced in ((1 / (1 + 2 * CAP * FEE), 1 / (1 + CAP * FEE)), (F(1), 1 - CAP * FEE)):
            self.assertLessEqual(abs(reduced - a), a * K * CAP)
            difference = (objective(a, CAP, CAP) - objective(reduced, ZERO, CAP)) / (a * CAP)
            self.assertGreater(difference, 0)
            for variant in VARIANTS:
                self.assertLessEqual(difference, terms[variant][0]["upper"])
        cases = synthetic_examples()
        self.assertTrue(all(F(row["mean_i"]) < 0 < F(row["change_per_unit"]) for row in cases.values()))
        self.assertEqual(F(cases["capital_from_sale"]["change_per_unit"]), F(1, 5000))


class ResearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows, cls.parts, cls.matrices, cls.cuts, cls.stops, cls.first = data_report(ROOT)
        cls.sections, cls.comparison = summarize(cls.rows, cls.parts, cls.matrices)

    def test_complete_research_counts_and_physical_cuts(self):
        self.assertEqual(len(self.rows), 768)
        self.assertEqual(len(self.parts), 1536)
        self.assertEqual(len(self.matrices), 24)
        self.assertEqual(len(self.cuts), 24)
        self.assertEqual(self.stops, [])
        self.assertEqual({row["status"] for row in self.rows}, {"UNKNOWN"})
        self.assertTrue(all(row["status"] == "OK" for row in self.cuts))
        for year in ("2019", "2021"):
            self.assertEqual([row["future_signals_removed"] for row in self.cuts if row["year"] == year],
                             list(range(11, -1, -1)))
        self.assertEqual([row["signal"] for row in self.matrices if row["replaced"] == "1"], ["2021-08-31"])

    def test_box_never_worse_and_additions_count_by_column(self):
        self.assertEqual(len(self.comparison), 384)
        self.assertTrue(all(F(row["tightening"]) > 0 for row in self.comparison))
        for variant in VARIANTS:
            totals = self.sections["all"]["by_variant"][variant]
            self.assertEqual(totals["covariance_nonzero"], 35)
            self.assertEqual(totals["capital_nonzero"], 384)
            self.assertEqual(totals["covariance_changes_strict_status"], 0)
            self.assertEqual(totals["capital_changes_strict_status"], 0)
            self.assertEqual(totals["negative_mean_both"], 0)
        best = self.sections["all"]["maximum_tightening"]
        self.assertEqual((best["signal"], best["security_id"]), ("2019-01-31", "CUSIP.26441C204"))
        self.assertTrue(F("18.81365") < F(best["tightening"]) * 10_000 < F("18.81366"))

    def test_proven_upper_uses_larger_of_two_exact_values_and_stable_keys(self):
        indexed = index(self.parts, (*KEY, "variant", "mode"))
        key_order = [(row["year"], row["signal"], row["security_id"], VARIANTS.index(row["variant"])) for row in self.rows]
        self.assertEqual(key_order, sorted(key_order))
        for row in self.rows:
            by_mode = [indexed[tuple(row[field] for field in KEY) + (row["variant"], mode)] for mode in MODES]
            self.assertEqual(F(row["upper"]), max(F(row[f"upper_{mode}"]) for mode in MODES))
            for mode, contribution in zip(MODES, by_mode, strict=True):
                expected = sum(F(contribution[name]) for name in ("mean", "covariance_term", "capital_term"))
                self.assertEqual(F(row[f"upper_{mode}"]), expected)

    def test_hashes_and_component_values_match_independent_centered_formula(self):
        window = next(row for row in checked_windows(ROOT) if row["signal"] == "2019-01-31")
        source = read_json(ROOT / R81 / "shared/signals_2019.json")
        query = signal_query(window, source)
        answer = analyze(query)
        names, matrices = feed.scenarios.build(query["snapshot"]["forecast"], query["signal"], query["active"])
        i = names.index("CUSIP.26441C204")
        for mode, matrix in matrices.items():
            self.assertEqual(answer["matrices"][f"{mode}_sha256"], query["snapshot"]["matrix_sha256"][mode])
            columns = list(zip(*matrix, strict=True))
            first = list(map(F, columns[i]))
            mean = sum(first) / 60
            negatives = []
            for j, column in enumerate(columns):
                if j == i:
                    continue
                second = list(map(F, column))
                mean_second = sum(second) / 60
                cov = sum((a - mean) * (b - mean_second) for a, b in zip(first, second, strict=True)) / 60
                if cov < 0:
                    negatives.append(-cov)
            expected = 3 * CAP * sum(sorted(negatives, reverse=True)[:8])
            component = next(row for row in answer["components"] if row["mode"] == mode and row["variant"] == "BOX"
                             and row["security_id"] == names[i])
            self.assertEqual(F(component["mean"]), mean)
            self.assertEqual(F(component["covariance_term"]), expected)

    def test_archived_hash_order_and_missing_method_stop_one_slice(self):
        bad_hash = deepcopy(self.first)
        bad_hash["snapshot"]["matrix_sha256"]["once"] = "0" * 64
        bad_mode = deepcopy(self.first)
        bad_mode["snapshot"]["forecast"]["forecasts"] = {}
        for case in (bad_hash, bad_mode, dict(self.first, active=list(reversed(self.first["active"]))),
                     dict(self.first, snapshot=None), dict(self.first, date=self.first["schedule"]["next_session"])):
            reply = analyze(case)
            self.assertEqual(set(reply), {"status", "issues"})
            self.assertEqual(reply["status"], "STOP")
            self.assertTrue(reply["issues"][0]["key"])

    def test_one_date_module_does_not_read_input_paths_or_keep_prior_call(self):
        first = deepcopy(self.first)
        with patch.object(Path, "open", side_effect=AssertionError("модуль обращается к файлу")):
            answer = analyze(first)
            analyze(dict(first, model="H"))
            self.assertEqual(analyze(first), answer)
        self.assertEqual(first, self.first)


if __name__ == "__main__":
    unittest.main()
