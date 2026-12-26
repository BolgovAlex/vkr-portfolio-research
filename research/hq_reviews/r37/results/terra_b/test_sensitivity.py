"""Проверки условных границ на закрепленных и изолированных входах"""

import copy
import csv
from fractions import Fraction
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))
import sensitivity as s


EXPECTED = {
    'H-B|FE_ONLY|COMMON_BY_EVENT': ('-2360.453671', '-2292.203671', 'NEGATIVE'),
    'H-B|FE_ONLY|INDEPENDENT_BY_BOOK': ('-2360.453671', '-2292.203671', 'NEGATIVE'),
    'H-B|ALL_EVENTS|COMMON_BY_EVENT': ('-2360.453671', '-2286.503671', 'NEGATIVE'),
    'H-B|ALL_EVENTS|INDEPENDENT_BY_BOOK': ('-2378.503671', '-2268.453671', 'NEGATIVE'),
    'H-M|FE_ONLY|COMMON_BY_EVENT': ('-65.762258', '-61.862258', 'NEGATIVE'),
    'H-M|FE_ONLY|INDEPENDENT_BY_BOOK': ('-130.112258', '2.487742', 'NEGATIVE|ZERO|POSITIVE'),
    'H-M|ALL_EVENTS|COMMON_BY_EVENT': ('-65.762258', '-61.862258', 'NEGATIVE'),
    'H-M|ALL_EVENTS|INDEPENDENT_BY_BOOK': ('-148.162258', '20.537742', 'NEGATIVE|ZERO|POSITIVE'),
    'B-M|FE_ONLY|COMMON_BY_EVENT': ('2230.341413', '2294.691413', 'POSITIVE'),
    'B-M|FE_ONLY|INDEPENDENT_BY_BOOK': ('2230.341413', '2294.691413', 'POSITIVE'),
    'B-M|ALL_EVENTS|COMMON_BY_EVENT': ('2224.641413', '2294.691413', 'POSITIVE'),
    'B-M|ALL_EVENTS|INDEPENDENT_BY_BOOK': ('2206.591413', '2312.741413', 'POSITIVE'),
}


class SensitivityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.books, cls.amounts, cls.events, cls.rights = s.load_inputs(ROOT)
        cls.result = s.compute(ROOT)

    def test_exact_nav_identity_and_retention_of_zero(self):
        expected = {'H': ('96247.122347', '86.3'), 'B': ('98539.326018', '23.75'),
                    'M': ('96308.984605', '82.4')}
        self.assertEqual(len(self.result['rights']), 18)
        for row in self.result['decomposition']:
            self.assertEqual((row['nav_usd'], row['open_rights_usd']), expected[row['model']])
            self.assertEqual((row['reconstructed_nav_usd'], row['residual_usd'], row['identity_status']),
                             (row['nav_usd'], '0', 'PASS'))
        zero = [r for r in self.result['rights'] if r['model'] == 'B' and r['security_id'] == s.FE[0]
                and r['origin'] == s.FE[1]]
        self.assertEqual(len(zero), 1)
        self.assertEqual((zero[0]['amount_usd'], zero[0]['amount_status'], zero[0]['book_stop_reason']),
                         ('0', 'KNOWN', 'overdue_open_right'))
        self.assertTrue(all(r['book_reachability'] == 'STOP_2020_03_02' for r in self.result['rights']))

    def test_twelve_exact_ranges_and_signs(self):
        actual = {r['range_id']: (r['lower_usd'], r['upper_usd'], r['possible_signs'])
                  for r in self.result['ranges']}
        self.assertEqual(actual, EXPECTED)
        self.assertEqual(sum(r['can_equal'] == 'YES' for r in self.result['ranges']), 2)
        self.assertTrue(all(r['status'] == 'PASS' for r in self.result['ranges']))

    def test_every_witness_substitutes_into_original_difference(self):
        by_range = {row['range_id']: row for row in self.result['ranges']}
        grouped = {}
        for row in self.result['witnesses']:
            grouped.setdefault((row['range_id'], row['target']), []).append(row)
        for (range_id, target), rows in grouped.items():
            with self.subTest(range_id=range_id, target=target):
                info = by_range[range_id]
                left, right = info['pair'].split('-')
                variables = {(row['security_id'], row['origin'], row['coefficient_model']):
                             Fraction(row['coefficient']) for row in rows}
                self.assertEqual(len(variables), len(rows))
                expected_count = len(self.events) * (1 if info['coupling'] == 'COMMON_BY_EVENT' else 3)
                self.assertEqual(len(rows), expected_count)
                self.assertTrue(all(0 <= value <= 1 for value in variables.values()))
                adjusted = {model: self.books[model]['nav'] for model in (left, right)}
                for event in self.events:
                    key = event['key']
                    active = info['scope'] == 'ALL_EVENTS' or key == s.FE
                    for model in (left, right):
                        variable = 'ALL' if info['coupling'] == 'COMMON_BY_EVENT' else model
                        coefficient = variables[key[0], key[1], variable]
                        if not active:
                            self.assertEqual(coefficient, 0)
                        adjusted[model] -= coefficient * self.amounts[(model, key)]
                difference = adjusted[left] - adjusted[right]
                expected = Fraction(info['lower_usd'] if target == 'LOWER' else
                                    info['upper_usd'] if target == 'UPPER' else '0')
                self.assertEqual(difference, expected)
                self.assertTrue(all(Fraction(row['achieved_difference_usd']) == expected for row in rows))
        self.assertEqual(len(grouped), 26)
        b_zero = [r for r in self.result['witnesses'] if r['security_id'] == s.FE[0]
                  and r['origin'] == s.FE[1] and r['coefficient_model'] == 'B']
        self.assertTrue(b_zero)
        self.assertTrue(all(r['amount_B_usd'] == '0' for r in b_zero))

    def test_absence_propagates_only_to_dependent_pairs_and_scopes(self):
        amounts = dict(self.amounts)
        amounts[('H', s.FE)] = None
        result = s.analyze(self.books, amounts, self.events)
        statuses = {r['model']: r['identity_status'] for r in result['decomposition']}
        self.assertEqual(statuses, {'H': 'UNKNOWN', 'B': 'PASS', 'M': 'PASS'})
        for row in result['ranges']:
            self.assertEqual(row['status'], 'PASS' if row['pair'] == 'B-M' else 'UNKNOWN')
            if row['status'] == 'UNKNOWN':
                self.assertEqual((row['lower_usd'], row['upper_usd'], row['possible_signs']),
                                 ('UNKNOWN', 'UNKNOWN', 'UNKNOWN'))
        jnj = next(event['key'] for event in self.events if event['symbol'] == 'JNJ')
        amounts = dict(self.amounts)
        amounts.pop(('H', jnj))
        result = s.analyze(self.books, amounts, self.events)
        for row in result['ranges']:
            dependent = row['pair'] in ('H-B', 'H-M') and row['scope'] == 'ALL_EVENTS'
            self.assertEqual(row['status'], 'UNKNOWN' if dependent else 'PASS')
        self.assertIsNone(s.money(''))
        self.assertIsNone(s.money('UNKNOWN'))
        self.assertEqual(s.money('0'), Fraction(0))

    def test_contradictory_nav_is_stop_for_affected_pairs(self):
        books = copy.deepcopy(self.books)
        books['H']['nav'] += 1
        result = s.analyze(books, self.amounts, self.events)
        self.assertEqual(next(r for r in result['decomposition'] if r['model'] == 'H')['identity_status'], 'STOP')
        for row in result['ranges']:
            self.assertEqual(row['status'], 'PASS' if row['pair'] == 'B-M' else 'STOP')

    def test_exact_boundary_and_singleton_equality(self):
        key = s.FE
        events = [dict(key=key, symbol='FE', planned_date='2020-03-01')]
        books = {'H': dict(nav=Fraction(11), equity=Fraction(0), cash=Fraction(10)),
                 'B': dict(nav=Fraction(10), equity=Fraction(0), cash=Fraction(10)),
                 'M': dict(nav=Fraction(10), equity=Fraction(0), cash=Fraction(10))}
        amounts = {('H', key): Fraction(1), ('B', key): Fraction(0), ('M', key): Fraction(0)}
        result, rows = s.bound(books, amounts, events, 'H', 'B', 'FE_ONLY', 'COMMON_BY_EVENT')
        self.assertEqual((result['lower_usd'], result['upper_usd'], result['possible_signs'], result['can_equal']),
                         ('0', '1', 'ZERO|POSITIVE', 'YES'))
        self.assertEqual({r['coefficient'] for r in rows if r['target'] == 'EQUAL'}, {'1'})
        books['H']['nav'] = Fraction(10)
        amounts['H', key] = Fraction(0)
        result, rows = s.bound(books, amounts, events, 'H', 'B', 'FE_ONLY', 'COMMON_BY_EVENT')
        self.assertEqual((result['lower_usd'], result['upper_usd'], result['possible_signs']), ('0', '0', 'ZERO'))
        self.assertEqual({r['coefficient'] for r in rows if r['target'] == 'EQUAL'}, {'0'})

    def test_hashes_and_read_boundary(self):
        used = []
        original = Path.read_bytes

        def recorded(path):
            absolute = path.resolve()
            if absolute.is_relative_to(ROOT):
                used.append(absolute.relative_to(ROOT).as_posix())
            return original(path)

        with patch.object(Path, 'read_bytes', recorded):
            result = s.compute(ROOT)
        self.assertEqual(set(used), set(s.INPUT_PINS))
        self.assertEqual(result['input_versions'], s.INPUT_PINS)
        for path in s.INPUT_PINS:
            target = (ROOT / path).resolve()

            def altered(file):
                raw = original(file)
                return raw + b' ' if file.resolve() == target else raw

            with self.subTest(path=path), patch.object(Path, 'read_bytes', altered):
                with self.assertRaisesRegex(ValueError, 'input_hash_mismatch'):
                    s.compute(ROOT)

    def test_unavailable_input_stops(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError, 'input_unavailable'):
                s.compute(Path(folder))

    def _mutated_prior(self, mutate):
        original = Path.read_bytes
        target = (ROOT / s.PRIOR).resolve()
        stream = io.StringIO(original(target).decode(), newline='')
        reader = csv.DictReader(stream)
        rows = list(reader)
        mutate(rows)
        output = io.StringIO(newline='')
        writer = csv.DictWriter(output, fieldnames=reader.fieldnames, lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)
        changed = output.getvalue().encode()
        pins = dict(s.INPUT_PINS, **{s.PRIOR: s.sha(changed)})

        def read(file):
            return changed if file.resolve() == target else original(file)

        return patch.object(Path, 'read_bytes', read), patch.dict(s.INPUT_PINS, pins, clear=True)

    def test_duplicate_right_and_inconsistent_fe_are_rejected(self):
        def duplicate(rows):
            rows[1] = dict(rows[0])

        a, b = self._mutated_prior(duplicate)
        with a, b, self.assertRaisesRegex(ValueError, 'duplicate_open_right'):
            s.compute(ROOT)

        def wrong_amount(rows):
            row = next(r for r in rows if r['model'] == 'B' and r['security_id'] == s.FE[0])
            row['amount_usd'] = '1'

        a, b = self._mutated_prior(wrong_amount)
        with a, b, self.assertRaisesRegex(ValueError, 'fe_dependency_mismatch'):
            s.compute(ROOT)

    def test_missing_source_amount_stays_unknown(self):
        def omit_amount(rows):
            row = next(r for r in rows if r['model'] == 'H' and r['security_id'] == s.FE[0])
            row['amount_usd'] = ''

        a, b = self._mutated_prior(omit_amount)
        with a, b:
            result = s.compute(ROOT)
        row = next(r for r in result['rights'] if r['model'] == 'H' and r['security_id'] == s.FE[0])
        self.assertEqual((row['amount_usd'], row['amount_status']), ('UNKNOWN', 'UNKNOWN'))
        self.assertEqual(next(r for r in result['decomposition'] if r['model'] == 'H')['identity_status'], 'UNKNOWN')
        self.assertTrue(all(r['status'] == ('PASS' if r['pair'] == 'B-M' else 'UNKNOWN') for r in result['ranges']))

    def test_calendar_context_mismatch_is_rejected(self):
        original = Path.read_bytes
        target = (ROOT / s.BETWEEN).resolve()
        raw = original(target)
        changed = raw.replace(b'2020-03-01,7,2020-02-28', b'2020-03-01,1,2020-02-28', 1)
        self.assertNotEqual(changed, raw)
        pins = dict(s.INPUT_PINS, **{s.BETWEEN: s.sha(changed)})

        def read(file):
            return changed if file.resolve() == target else original(file)

        with patch.object(Path, 'read_bytes', read), patch.dict(s.INPUT_PINS, pins, clear=True):
            with self.assertRaisesRegex(ValueError, 'fe_calendar_context_mismatch'):
                s.compute(ROOT)

    def test_repeat_is_deterministic(self):
        self.assertEqual(s.compute(ROOT), self.result)


if __name__ == '__main__':
    unittest.main()
