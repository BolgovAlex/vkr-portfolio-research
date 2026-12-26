"""Проверки точных кривых и свидетелей условной оценки"""

from collections import defaultdict
from fractions import Fraction
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))
import thresholds as t


class ThresholdTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.books, cls.amounts, cls.endpoints = t.load_inputs(ROOT)
        cls.result = t.compute(ROOT)
        cls.curves = {(r['pair'], r['scope']): r for r in cls.result['curves']}

    def test_six_curves_and_twelve_r37_endpoint_checks(self):
        self.assertEqual(len(self.result['curves']), 6)
        self.assertEqual(len(self.result['endpoint_checks']), 12)
        self.assertTrue(all(r['status'] == 'PASS' for r in self.result['endpoint_checks']))
        self.assertTrue(all(r['actual_credit'] == 'UNKNOWN' for r in self.result['endpoint_checks']))
        self.assertEqual(self.amounts['B', t.FE], 0)
        self.assertTrue(all(r['source_flow_status'] == 'STOP_2020_03_02'
                            and r['actual_credit'] == r['cash_available'] == 'UNKNOWN'
                            for r in self.result['curves']))

    def test_exact_tie_threshold_and_strict_infimum(self):
        expected = {'FE_ONLY': Fraction(30931129, 32175000), 'ALL_EVENTS': Fraction(30931129, 41200000)}
        for scope, threshold in expected.items():
            row = self.curves['H-M', scope]
            self.assertEqual((row['tie_status'], Fraction(row['tie_delta_min']), row['tie_minimum_attained']),
                             ('REACHABLE', threshold, 'YES'))
            self.assertEqual((row['strict_reverse_status'], Fraction(row['strict_infimum_delta']),
                              row['strict_infimum_attained'], row['strict_minimum_delta']),
                             ('REACHABLE', threshold, 'NO', 'NOT_ATTAINED'))
            self.assertEqual(row['strict_condition'], 'delta>' + str(threshold) + ';delta<=1')
            u0, slope = Fraction(row['upper_intercept_usd']), Fraction(row['upper_delta_coefficient_usd'])
            self.assertEqual(u0 + slope * threshold, 0)
            epsilon = min(threshold, 1 - threshold) / 2
            self.assertLess(u0 + slope * (threshold - epsilon), 0)
            self.assertGreater(u0 + slope * (threshold + epsilon), 0)
        for pair in ('H-B', 'B-M'):
            for scope in ('FE_ONLY', 'ALL_EVENTS'):
                row = self.curves[pair, scope]
                self.assertEqual((row['tie_status'], row['strict_reverse_status']),
                                 ('NOT_REACHABLE', 'NOT_REACHABLE'))

    def test_affine_bounds_match_independent_vertex_enumeration(self):
        for (pair, scope), row in self.curves.items():
            left, right = pair.split('-')
            baseline = self.books[left]['nav'] - self.books[right]['nav']
            for delta in (Fraction(0), Fraction(1, 3), Fraction(2, 3), Fraction(1)):
                vertices = ((0, 0), (delta, 0), (1, 1-delta), (1, 1), (1-delta, 1), (0, delta))
                lower, upper = baseline, baseline
                for sid, origin, symbol in t.EVENTS:
                    key = sid, origin
                    if scope == 'FE_ONLY' and key != t.FE:
                        continue
                    x, y = self.amounts[left, key], self.amounts[right, key]
                    candidates = [-x * a + y * b for a, b in vertices]
                    lower += min(candidates)
                    upper += max(candidates)
                self.assertEqual(lower, Fraction(row['lower_intercept_usd']) +
                                 delta * Fraction(row['lower_delta_coefficient_usd']))
                self.assertEqual(upper, Fraction(row['upper_intercept_usd']) +
                                 delta * Fraction(row['upper_delta_coefficient_usd']))

    def test_every_witness_is_feasible_and_substitutes_exactly(self):
        groups = defaultdict(list)
        for row in self.result['witnesses']:
            self.assertEqual(tuple(row), t.WITNESS_FIELDS)
            groups[row['curve_id'], row['target']].append(row)
        self.assertEqual(len(self.result['witnesses']), 504)
        self.assertEqual(len(groups), 28)
        for (curve_id, target), rows in groups.items():
            row = rows[0]
            left, right = row['pair'].split('-')
            delta = Fraction(row['delta'])
            curve = self.curves[row['pair'], row['scope']]
            self.assertEqual(len(rows), 18)
            coeff = {(r['coefficient_model'], r['security_id'], r['origin']): Fraction(r['coefficient']) for r in rows}
            self.assertEqual(len(coeff), 18)
            total = self.books[left]['nav'] - self.books[right]['nav']
            for sid, origin, symbol in t.EVENTS:
                key = sid, origin
                values = {m: coeff[m, sid, origin] for m in t.MODELS}
                self.assertTrue(all(0 <= v <= 1 for v in values.values()))
                self.assertTrue(all(abs(values[x] - values[y]) <= delta for x, y in t.PAIRS))
                if row['scope'] == 'FE_ONLY' and key != t.FE:
                    self.assertTrue(all(v == 0 for v in values.values()))
                    continue
                total += -values[left] * self.amounts[left, key] + values[right] * self.amounts[right, key]
            if target.startswith('LOWER'):
                expected = Fraction(curve['lower_intercept_usd']) + delta * Fraction(curve['lower_delta_coefficient_usd'])
            elif target.startswith('UPPER'):
                expected = Fraction(curve['upper_intercept_usd']) + delta * Fraction(curve['upper_delta_coefficient_usd'])
            elif target == 'TIE_MIN':
                expected = Fraction(0)
            else:
                self.assertEqual(target, 'STRICT_SAMPLE')
                expected = Fraction(rows[0]['achieved_difference_usd'])
                self.assertGreater(total, 0) if Fraction(curve['baseline_usd']) < 0 else self.assertLess(total, 0)
            self.assertEqual(total, expected)
            self.assertTrue(all(Fraction(r['achieved_difference_usd']) == total for r in rows))
            fe_b = next(r for r in rows if r['security_id'] == t.FE[0] and r['origin'] == t.FE[1]
                        and r['coefficient_model'] == 'B')
            self.assertEqual(fe_b['amount_usd'], '0')

    def test_missing_amount_only_invalidates_dependent_curves(self):
        amounts = dict(self.amounts)
        amounts['H', t.FE] = None
        result = t.analyze(self.books, amounts)
        for row in result['curves']:
            affected = row['pair'] in ('H-B', 'H-M')
            self.assertEqual(row['status'], 'UNKNOWN' if affected else 'PASS')
            if affected:
                self.assertEqual((row['tie_delta_min'], row['strict_infimum_delta']), ('UNKNOWN', 'UNKNOWN'))
        self.assertTrue(all(r['pair'] == 'B-M' for r in result['witnesses']))
        amounts = dict(self.amounts)
        jnj = next(event[:2] for event in t.EVENTS if event[2] == 'JNJ')
        amounts['H', jnj] = None
        for row in t.analyze(self.books, amounts)['curves']:
            affected = row['pair'] in ('H-B', 'H-M') and row['scope'] == 'ALL_EVENTS'
            self.assertEqual(row['status'], 'UNKNOWN' if affected else 'PASS')

    def test_tie_at_one_without_strict_reversal(self):
        books = {'H': {'nav': Fraction(0)}, 'B': {'nav': Fraction(1)}, 'M': {'nav': Fraction(0)}}
        amounts = {(m, e[:2]): Fraction(0) for m in t.MODELS for e in t.EVENTS}
        amounts['H', t.FE] = amounts['B', t.FE] = Fraction(1)
        row, witnesses = t.curve(books, amounts, 'H', 'B', 'FE_ONLY')
        self.assertEqual((row['tie_delta_min'], row['tie_minimum_attained'], row['strict_reverse_status']),
                         ('1', 'YES', 'NOT_REACHABLE'))
        self.assertEqual({r['target'] for r in witnesses}, {'LOWER_D0', 'UPPER_D0', 'LOWER_D1', 'UPPER_D1', 'TIE_MIN'})

    def test_tie_at_zero_has_open_strict_infimum(self):
        books = {'H': {'nav': Fraction(0)}, 'B': {'nav': Fraction(1)}, 'M': {'nav': Fraction(0)}}
        amounts = {(m, e[:2]): Fraction(0) for m in t.MODELS for e in t.EVENTS}
        amounts['H', t.FE], amounts['B', t.FE] = Fraction(1), Fraction(2)
        row, witnesses = t.curve(books, amounts, 'H', 'B', 'FE_ONLY')
        self.assertEqual((row['tie_delta_min'], row['strict_infimum_delta'], row['strict_infimum_attained'],
                          row['strict_minimum_delta']), ('0', '0', 'NO', 'NOT_ATTAINED'))
        self.assertEqual(row['strict_condition'], 'delta>0;delta<=1')
        self.assertIn('STRICT_SAMPLE', {r['target'] for r in witnesses})

    def test_strict_reverse_already_possible_at_zero(self):
        books = {'H': {'nav': Fraction(0)}, 'B': {'nav': Fraction(1)}, 'M': {'nav': Fraction(0)}}
        amounts = {(m, e[:2]): Fraction(0) for m in t.MODELS for e in t.EVENTS}
        amounts['H', t.FE], amounts['B', t.FE] = Fraction(1), Fraction(3)
        row, witnesses = t.curve(books, amounts, 'H', 'B', 'FE_ONLY')
        self.assertEqual((row['tie_delta_min'], row['strict_infimum_delta'], row['strict_infimum_attained'],
                          row['strict_minimum_delta'], row['strict_sample_delta']), ('0', '0', 'YES', '0', '0'))
        self.assertEqual(row['strict_condition'], '0<=delta<=1')
        self.assertIn('TIE_MIN', {r['target'] for r in witnesses})

    def test_positive_baseline_reversal_has_open_infimum(self):
        books = {'H': {'nav': Fraction(2)}, 'B': {'nav': Fraction(1)}, 'M': {'nav': Fraction(0)}}
        amounts = {(m, e[:2]): Fraction(0) for m in t.MODELS for e in t.EVENTS}
        amounts['H', t.FE], amounts['B', t.FE] = Fraction(2), Fraction(1)
        row, witnesses = t.curve(books, amounts, 'H', 'B', 'FE_ONLY')
        self.assertEqual((row['tie_delta_min'], row['strict_infimum_delta'], row['strict_infimum_attained'],
                          row['strict_minimum_delta']), ('0', '0', 'NO', 'NOT_ATTAINED'))
        strict = [r for r in witnesses if r['target'] == 'STRICT_SAMPLE']
        self.assertTrue(strict and Fraction(strict[0]['achieved_difference_usd']) < 0)

    def test_zero_baseline_has_no_initial_sign_to_reverse(self):
        books = {m: {'nav': Fraction(1)} for m in t.MODELS}
        amounts = {(m, e[:2]): Fraction(0) for m in t.MODELS for e in t.EVENTS}
        row, _ = t.curve(books, amounts, 'H', 'B', 'FE_ONLY')
        self.assertEqual((row['tie_delta_min'], row['strict_reverse_status']), ('0', 'NOT_APPLICABLE_BASELINE_ZERO'))

    def test_known_zero_and_unknown_are_different(self):
        self.assertEqual(t.money('0'), Fraction(0))
        self.assertIsNone(t.money('UNKNOWN'))
        self.assertIsNone(t.money(''))
        with self.assertRaisesRegex(ValueError, 'negative_amount'):
            t.money('-0.01')
        with self.assertRaisesRegex(ValueError, 'invalid_delta'):
            t._extreme_vector(self.amounts, 'H', 'M', {t.FE}, Fraction(2), 'UPPER')

    def test_pins_and_read_boundary(self):
        used, original = [], Path.read_bytes

        def recorded(path):
            absolute = path.resolve()
            if absolute.is_relative_to(ROOT):
                used.append(absolute.relative_to(ROOT).as_posix())
            return original(path)

        with patch.object(Path, 'read_bytes', recorded):
            t.compute(ROOT)
        self.assertEqual(set(used), set(t.INPUT_PINS))
        self.assertEqual(self.result['input_versions'], t.INPUT_PINS)

    def test_unavailable_or_tampered_input_stops(self):
        original = Path.read_bytes
        for path in t.INPUT_PINS:
            target = (ROOT / path).resolve()

            def missing(file):
                if file.resolve() == target:
                    raise FileNotFoundError('missing')
                return original(file)

            def altered(file):
                raw = original(file)
                return raw + b' ' if file.resolve() == target else raw

            with self.subTest(path=path, kind='missing'), patch.object(Path, 'read_bytes', missing):
                with self.assertRaisesRegex(ValueError, 'input_unavailable'):
                    t.compute(ROOT)
            with self.subTest(path=path, kind='changed'), patch.object(Path, 'read_bytes', altered):
                with self.assertRaisesRegex(ValueError, 'input_hash_mismatch'):
                    t.compute(ROOT)

    def test_duplicate_right_and_wrong_reference_are_rejected(self):
        original = t.parse_csv

        def duplicate(raw):
            rows = original(raw)
            if rows and 'amount_status' in rows[0]:
                rows[-1] = dict(rows[0])
            return rows

        with patch.object(t, 'parse_csv', duplicate):
            with self.assertRaisesRegex(ValueError, 'duplicate_or_invalid_right'):
                t.load_inputs(ROOT)
        altered = {key: dict(row) for key, row in self.endpoints.items()}
        altered['H-M', 'FE_ONLY', 'COMMON_BY_EVENT']['minimum_usd'] = '0'
        with self.assertRaisesRegex(ValueError, 'endpoint_mismatch'):
            t.compare_endpoints(self.result['curves'], altered)


if __name__ == '__main__':
    unittest.main()
