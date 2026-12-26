"""Независимая сверка точных диапазонов и свидетелей"""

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
import sensitivity


class DeliveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = run.calculate(ROOT)

    def test_exact_bounds_for_all_pairs_and_scenarios(self):
        expected = {
            ('H-B', 'FE_ONLY', 'COMMON_BY_EVENT'): ('-2360.453671', '-2292.203671'),
            ('H-B', 'FE_ONLY', 'INDEPENDENT_BY_BOOK'): ('-2360.453671', '-2292.203671'),
            ('H-B', 'ALL_EVENTS', 'COMMON_BY_EVENT'): ('-2360.453671', '-2286.503671'),
            ('H-B', 'ALL_EVENTS', 'INDEPENDENT_BY_BOOK'): ('-2378.503671', '-2268.453671'),
            ('H-M', 'FE_ONLY', 'COMMON_BY_EVENT'): ('-65.762258', '-61.862258'),
            ('H-M', 'FE_ONLY', 'INDEPENDENT_BY_BOOK'): ('-130.112258', '2.487742'),
            ('H-M', 'ALL_EVENTS', 'COMMON_BY_EVENT'): ('-65.762258', '-61.862258'),
            ('H-M', 'ALL_EVENTS', 'INDEPENDENT_BY_BOOK'): ('-148.162258', '20.537742'),
            ('B-M', 'FE_ONLY', 'COMMON_BY_EVENT'): ('2230.341413', '2294.691413'),
            ('B-M', 'FE_ONLY', 'INDEPENDENT_BY_BOOK'): ('2230.341413', '2294.691413'),
            ('B-M', 'ALL_EVENTS', 'COMMON_BY_EVENT'): ('2224.641413', '2294.691413'),
            ('B-M', 'ALL_EVENTS', 'INDEPENDENT_BY_BOOK'): ('2206.591413', '2312.741413'),
        }
        rows = {(r['pair'], r['scope'], r['coupling']): r for r in self.result['ranges']}
        self.assertEqual(set(rows), set(expected))
        for key, (lower, upper) in expected.items():
            with self.subTest(key=key):
                row = rows[key]
                self.assertEqual((row['status'], Fraction(row['lower_usd']), Fraction(row['upper_usd'])),
                                 ('PASS', Fraction(lower), Fraction(upper)))
                equal = key[0] == 'H-M' and key[2] == 'INDEPENDENT_BY_BOOK'
                self.assertEqual(row['can_equal'], 'YES' if equal else 'NO')
                signs = 'NEGATIVE|ZERO|POSITIVE' if equal else 'POSITIVE' if key[0] == 'B-M' else 'NEGATIVE'
                self.assertEqual(row['possible_signs'], signs)

    def test_each_witness_reconstructs_difference_from_original_amounts(self):
        rights = {(r['model'], r['security_id'], r['origin']): Fraction(r['amount_usd'])
                  for r in self.result['rights']}
        events = {(r['security_id'], r['origin']) for r in self.result['rights']}
        self.assertEqual((len(rights), len(events), rights['B', *sensitivity.FE]), (18, 6, 0))
        nav = {r['model']: Fraction(r['nav_usd']) for r in self.result['decomposition']}
        groups = defaultdict(list)
        for row in self.result['witnesses']:
            groups[row['range_id'], row['target']].append(row)
        for result in self.result['ranges']:
            left, right = result['pair'].split('-')
            expected_targets = {'LOWER': Fraction(result['lower_usd']), 'UPPER': Fraction(result['upper_usd'])}
            if result['can_equal'] == 'YES':
                expected_targets['EQUAL'] = Fraction(0)
            for target, expected in expected_targets.items():
                with self.subTest(range_id=result['range_id'], target=target):
                    witness = groups[result['range_id'], target]
                    coeff = {(r['coefficient_model'], r['security_id'], r['origin']): Fraction(r['coefficient'])
                             for r in witness}
                    models = ('ALL',) if result['coupling'] == 'COMMON_BY_EVENT' else ('H', 'B', 'M')
                    self.assertEqual(set(coeff), {(m, *event) for m in models for event in events})
                    self.assertEqual(len(coeff), len(witness))
                    self.assertTrue(all(0 <= value <= 1 for value in coeff.values()))
                    total = nav[left] - nav[right]
                    for event in events:
                        if result['scope'] == 'FE_ONLY' and event != sensitivity.FE:
                            self.assertTrue(all(coeff[m, *event] == 0 for m in models))
                            continue
                        a, b = rights[left, *event], rights[right, *event]
                        if result['coupling'] == 'COMMON_BY_EVENT':
                            total -= coeff['ALL', *event] * (a - b)
                        else:
                            total -= coeff[left, *event] * a
                            total += coeff[right, *event] * b
                    self.assertEqual(total, expected)
                    self.assertTrue(all(Fraction(r['achieved_difference_usd']) == expected for r in witness))
            self.assertEqual(bool(groups.get((result['range_id'], 'EQUAL'))), result['can_equal'] == 'YES')

    def test_missing_amount_only_invalidates_dependent_range(self):
        books, amounts, events, _ = sensitivity.load_inputs(ROOT)
        jnj = next(r['key'] for r in events if r['symbol'] == 'JNJ')
        amounts['H', jnj] = None
        result = sensitivity.analyze(books, amounts, events)
        decomposition = {r['model']: r for r in result['decomposition']}
        self.assertEqual(decomposition['H']['identity_status'], 'UNKNOWN')
        self.assertEqual(decomposition['B']['identity_status'], 'PASS')
        for row in result['ranges']:
            affected = 'H' in row['pair'] and row['scope'] == 'ALL_EVENTS'
            self.assertEqual(row['status'], 'UNKNOWN' if affected else 'PASS')
            if affected:
                self.assertEqual((row['lower_usd'], row['upper_usd'], row['possible_signs']),
                                 ('UNKNOWN', 'UNKNOWN', 'UNKNOWN'))

    def test_documented_tie_example_is_exact(self):
        nav = {r['model']: Fraction(r['nav_usd']) for r in self.result['decomposition']}
        self.assertEqual(nav['H'] - nav['M'] + Fraction('64.35') * Fraction(30931129, 32175000), 0)

    def test_input_access_is_limited_to_four_pinned_tables(self):
        original, used = Path.read_bytes, []

        def recorded(path):
            absolute = path.resolve()
            if absolute.is_relative_to(ROOT):
                used.append(absolute.relative_to(ROOT).as_posix())
            return original(path)

        with patch.object(Path, 'read_bytes', recorded):
            run.calculate(ROOT)
        self.assertEqual(set(used), set(sensitivity.INPUT_PINS) |
                         {'research/hq_reviews/r37/results/terra_b/sensitivity.py'})

    def test_missing_input_stops_without_partial_output(self):
        original = Path.read_bytes
        target = (ROOT / sensitivity.PRIOR).resolve()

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

    def test_unknown_amounts_publish_complete_outputs_with_empty_or_partial_witnesses(self):
        books, initial_amounts, events, original_rights = sensitivity.load_inputs(ROOT)
        for missing_models in (('H',), ('H', 'B')):
            with self.subTest(missing_models=missing_models), tempfile.TemporaryDirectory() as folder:
                amounts = dict(initial_amounts)
                for model in missing_models:
                    amounts[model, sensitivity.FE] = None
                analyzed = sensitivity.analyze(books, amounts, events)
                rights = [dict(row) for row in original_rights]
                for row in rights:
                    if row['model'] in missing_models and (row['security_id'], row['origin']) == sensitivity.FE:
                        row.update(amount_usd='UNKNOWN', amount_status='UNKNOWN')
                data = dict(decomposition=analyzed['decomposition'], rights=rights, ranges=analyzed['ranges'],
                            witnesses=analyzed['witnesses'],
                            input_versions=[dict(path=p, sha256=v) for p, v in sorted(sensitivity.INPUT_PINS.items())])
                target = Path(folder) / 'out'
                stdout = io.StringIO()
                with patch.object(run, 'calculate', return_value=data), redirect_stdout(stdout):
                    run.main(ROOT, target)
                self.assertTrue(stdout.getvalue().startswith('UNKNOWN:'))
                self.assertEqual({p.name for p in target.iterdir()},
                                 {'decomposition.csv', 'rights.csv', 'ranges.csv', 'witnesses.csv',
                                  'input_versions.csv', 'output.sha256'})
                with (target / 'witnesses.csv').open(newline='', encoding='utf-8') as stream:
                    reader = csv.DictReader(stream)
                    self.assertEqual(tuple(reader.fieldnames), run.WITNESS_FIELDS)
                    witnesses = list(reader)
                self.assertEqual(bool(witnesses), len(missing_models) == 1)
                with (target / 'ranges.csv').open(newline='', encoding='utf-8') as stream:
                    ranges = list(csv.DictReader(stream))
                unknown = sum(row['status'] == 'UNKNOWN' for row in ranges)
                self.assertEqual(unknown, 8 if len(missing_models) == 1 else 12)
                for line in (target / 'output.sha256').read_text(encoding='utf-8').splitlines():
                    digest, name = line.split('  ', 1)
                    self.assertEqual(hashlib.sha256((target / name).read_bytes()).hexdigest(), digest)


if __name__ == '__main__':
    unittest.main()
