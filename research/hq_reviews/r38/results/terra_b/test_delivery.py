"""Независимая сверка границ, свидетелей и выдачи UNKNOWN"""

from collections import defaultdict
from contextlib import redirect_stdout
import csv
from fractions import Fraction
import hashlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))
import run
import thresholds


class DeliveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = run.calculate(ROOT)
        with (ROOT / thresholds.RIGHTS).open(newline='', encoding='utf-8') as stream:
            rows = list(csv.DictReader(stream))
        cls.amounts = {(r['model'], r['security_id'], r['origin']): Fraction(r['amount_usd']) for r in rows}
        with (ROOT / thresholds.BOOKS).open(newline='', encoding='utf-8') as stream:
            cls.nav = {r['model']: Fraction(r['nav_usd']) for r in csv.DictReader(stream)}
        cls.events = {(r['security_id'], r['origin']) for r in rows}

    def test_exact_bounds_match_independent_vertex_enumeration(self):
        self.assertEqual((len(self.amounts), len(self.events), self.amounts['B', *thresholds.FE]), (18, 6, 0))
        self.assertEqual(len(self.result['curves']), 6)
        for row in self.result['curves']:
            left, right = row['pair'].split('-')
            events = self.events if row['scope'] == 'ALL_EVENTS' else {thresholds.FE}
            base = self.nav[left] - self.nav[right]
            for delta in (Fraction(0), Fraction(1, 4), Fraction(2, 3), Fraction(1)):
                vertices = ((0, 0), (delta, 0), (1, 1-delta), (1, 1), (1-delta, 1), (0, delta))
                minimum = maximum = base
                for event in events:
                    x, y = self.amounts[left, *event], self.amounts[right, *event]
                    values = [-a*x + b*y for a, b in vertices]
                    minimum += min(values)
                    maximum += max(values)
                actual_lower = Fraction(row['lower_intercept_usd']) + delta * Fraction(row['lower_delta_coefficient_usd'])
                actual_upper = Fraction(row['upper_intercept_usd']) + delta * Fraction(row['upper_delta_coefficient_usd'])
                with self.subTest(curve=row['curve_id'], delta=delta):
                    self.assertEqual((actual_lower, actual_upper), (minimum, maximum))
        self.assertEqual(len(self.result['endpoint_checks']), 12)
        self.assertTrue(all(r['status'] == 'PASS' and r['reason'] == 'exact_match_to_r37'
                            for r in self.result['endpoint_checks']))

    def test_minimum_tie_and_strict_infimum_are_distinct(self):
        rows = {r['curve_id']: r for r in self.result['curves']}
        for scope, threshold in (('FE_ONLY', Fraction(30931129, 32175000)),
                                 ('ALL_EVENTS', Fraction(30931129, 41200000))):
            row = rows['H-M|' + scope]
            self.assertEqual((row['tie_status'], Fraction(row['tie_delta_min']), row['tie_minimum_attained']),
                             ('REACHABLE', threshold, 'YES'))
            self.assertEqual((row['strict_reverse_status'], Fraction(row['strict_infimum_delta']),
                              row['strict_infimum_attained'], row['strict_minimum_delta']),
                             ('REACHABLE', threshold, 'NO', 'NOT_ATTAINED'))
            upper = lambda d: Fraction(row['upper_intercept_usd']) + d * Fraction(row['upper_delta_coefficient_usd'])
            self.assertLess(upper(threshold / 2), 0)
            self.assertEqual(upper(threshold), 0)
            self.assertGreater(upper((threshold + 1) / 2), 0)
        for key, row in rows.items():
            if not key.startswith('H-M|'):
                self.assertEqual((row['tie_status'], row['strict_reverse_status']),
                                 ('NOT_REACHABLE', 'NOT_REACHABLE'))

    def test_all_witnesses_obey_delta_and_reproduce_original_nav_difference(self):
        curves = {r['curve_id']: r for r in self.result['curves']}
        groups = defaultdict(list)
        for row in self.result['witnesses']:
            groups[row['curve_id'], row['target'], row['delta']].append(row)
        self.assertEqual(len(self.result['witnesses']), 504)
        self.assertEqual(len(groups), 28)
        for (curve_id, target, raw_delta), rows in groups.items():
            with self.subTest(curve=curve_id, target=target, delta=raw_delta):
                curve = curves[curve_id]
                left, right = curve['pair'].split('-')
                delta = Fraction(raw_delta)
                coefficients = {(r['coefficient_model'], r['security_id'], r['origin']): Fraction(r['coefficient'])
                                for r in rows}
                self.assertEqual(len(rows), len(coefficients))
                self.assertEqual(set(coefficients), {(m, *event) for m in 'HBM' for event in self.events})
                self.assertTrue(all(0 <= c <= 1 for c in coefficients.values()))
                self.assertTrue(all(Fraction(r['amount_usd']) ==
                                    self.amounts[r['coefficient_model'], r['security_id'], r['origin']] for r in rows))
                total = self.nav[left] - self.nav[right]
                for event in self.events:
                    values = [coefficients[m, *event] for m in 'HBM']
                    self.assertTrue(all(abs(a-b) <= delta for a in values for b in values))
                    if curve['scope'] == 'FE_ONLY' and event != thresholds.FE:
                        self.assertEqual(values, [0, 0, 0])
                    total -= coefficients[left, *event] * self.amounts[left, *event]
                    total += coefficients[right, *event] * self.amounts[right, *event]
                lower = Fraction(curve['lower_intercept_usd']) + delta * Fraction(curve['lower_delta_coefficient_usd'])
                upper = Fraction(curve['upper_intercept_usd']) + delta * Fraction(curve['upper_delta_coefficient_usd'])
                if target.startswith('LOWER'):
                    self.assertEqual(total, lower)
                elif target.startswith('UPPER'):
                    self.assertEqual(total, upper)
                elif target == 'TIE_MIN':
                    self.assertEqual((total, delta), (0, Fraction(curve['tie_delta_min'])))
                elif target == 'STRICT_SAMPLE':
                    self.assertLess(Fraction(curve['baseline_usd']) * total, 0)
                else:
                    self.fail('unexpected witness target')
                self.assertTrue(all(Fraction(r['achieved_difference_usd']) == total for r in rows))
                self.assertTrue(all(r['source_flow_status'] == 'STOP_2020_03_02'
                                    and r['actual_credit'] == 'UNKNOWN' for r in rows))
                self.assertEqual((curve['source_flow_status'], curve['actual_credit'], curve['cash_available']),
                                 ('STOP_2020_03_02', 'UNKNOWN', 'UNKNOWN'))

    def test_input_access_is_limited_to_three_pinned_tables(self):
        original, used = Path.read_bytes, []

        def recorded(path):
            absolute = path.resolve()
            if absolute.is_relative_to(ROOT):
                used.append(absolute.relative_to(ROOT).as_posix())
            return original(path)

        with patch.object(Path, 'read_bytes', recorded):
            run.calculate(ROOT)
        self.assertEqual(set(used), set(thresholds.INPUT_PINS) |
                         {'research/hq_reviews/r38/results/terra_b/thresholds.py'})

    def test_tie_at_one_and_strict_change_at_or_after_zero(self):
        books, initial, _ = thresholds.load_inputs(ROOT)
        amounts = dict(initial)
        books = {model: dict(value) for model, value in books.items()}
        amounts['H', thresholds.FE] = Fraction(10)
        amounts['M', thresholds.FE] = Fraction(20)
        books['H']['nav'], books['M']['nav'] = Fraction(100), Fraction(110)
        zero_touch, _ = thresholds.curve(books, amounts, 'H', 'M', 'FE_ONLY')
        self.assertEqual((zero_touch['tie_delta_min'], zero_touch['strict_infimum_delta'],
                          zero_touch['strict_infimum_attained'], zero_touch['strict_minimum_delta']),
                         ('0', '0', 'NO', 'NOT_ATTAINED'))
        books['M']['nav'] = Fraction(105)
        zero_strict, _ = thresholds.curve(books, amounts, 'H', 'M', 'FE_ONLY')
        self.assertEqual((zero_strict['strict_infimum_delta'], zero_strict['strict_infimum_attained'],
                          zero_strict['strict_minimum_delta']), ('0', 'YES', '0'))
        amounts['H', thresholds.FE] = Fraction(20)
        amounts['M', thresholds.FE] = Fraction(10)
        books['M']['nav'] = Fraction(110)
        one_touch, _ = thresholds.curve(books, amounts, 'H', 'M', 'FE_ONLY')
        self.assertEqual((one_touch['tie_delta_min'], one_touch['tie_minimum_attained'],
                          one_touch['strict_reverse_status']), ('1', 'YES', 'NOT_REACHABLE'))

    def test_unknown_curves_are_published_with_empty_or_partial_witnesses(self):
        books, initial, endpoints = thresholds.load_inputs(ROOT)
        for missing_models in (('H',), ('H', 'B')):
            with self.subTest(missing_models=missing_models), tempfile.TemporaryDirectory() as folder:
                amounts = dict(initial)
                for model in missing_models:
                    amounts[model, thresholds.FE] = None
                result = thresholds.analyze(books, amounts)
                checks = thresholds.compare_endpoints(result['curves'], endpoints)
                data = dict(curves=result['curves'], witnesses=result['witnesses'], endpoint_checks=checks,
                            witness_fields=thresholds.WITNESS_FIELDS,
                            input_versions=[dict(path=p, sha256=v) for p, v in sorted(thresholds.INPUT_PINS.items())])
                output = Path(folder) / 'out'
                stdout = io.StringIO()
                with patch.object(run, 'calculate', return_value=data), redirect_stdout(stdout):
                    run.main(ROOT, output)
                self.assertTrue(stdout.getvalue().startswith('UNKNOWN:'))
                self.assertEqual({p.name for p in output.iterdir()},
                                 {'curves.csv', 'witnesses.csv', 'endpoint_checks.csv', 'input_versions.csv',
                                  'output.sha256'})
                with (output / 'witnesses.csv').open(newline='', encoding='utf-8') as stream:
                    reader = csv.DictReader(stream)
                    self.assertEqual(tuple(reader.fieldnames), thresholds.WITNESS_FIELDS)
                    witnesses = list(reader)
                self.assertEqual(bool(witnesses), len(missing_models) == 1)
                self.assertEqual(sum(r['status'] == 'UNKNOWN' for r in result['curves']),
                                 4 if len(missing_models) == 1 else 6)
                for line in (output / 'output.sha256').read_text(encoding='utf-8').splitlines():
                    digest, name = line.split('  ', 1)
                    self.assertEqual(hashlib.sha256((output / name).read_bytes()).hexdigest(), digest)

    def test_missing_source_stops_before_creating_output(self):
        original = Path.read_bytes
        target = (ROOT / thresholds.RIGHTS).resolve()

        def missing(path):
            if path.resolve() == target:
                raise FileNotFoundError('missing rights')
            return original(path)

        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / 'out'
            with patch.object(Path, 'read_bytes', missing):
                with self.assertRaisesRegex(ValueError, 'input_unavailable'):
                    run.main(ROOT, output)
            self.assertFalse(output.exists())


if __name__ == '__main__':
    unittest.main()
