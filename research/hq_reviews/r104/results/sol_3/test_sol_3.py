import csv
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from archive import archive_study, local_overlap, witness
from rights import accrue, release
from run import calculate
from teaching import call_examples, simulate


ROOT = Path(__file__).resolve().parents[5]


class RightsTest(unittest.TestCase):
    def test_isolated_import_and_contract(self):
        path = Path(__file__).with_name('rights.py')
        subprocess.run([sys.executable, '-I', '-B', '-c', '''
from importlib.util import module_from_spec, spec_from_file_location
from inspect import signature
import sys
m = spec_from_file_location('r104_rights', sys.argv[1])
module = module_from_spec(m)
m.loader.exec_module(module)
assert list(signature(module.accrue).parameters) == ['month', 'old', 'units', 'sale']
assert list(signature(module.release).parameters) == ['cash', 'claims', 'confirmed']
claims = module.accrue('2020-12', (60, 80), (250000, 100000), 399880000)
assert claims == {'2020-12/S': 399880000, '2020-12/A': 15000000, '2020-12/B': 8000000}
assert module.release(3, claims, ('2020-12/B',)) == (8000003, {'2020-12/S': 399880000, '2020-12/A': 15000000})
''', str(path)], check=True)

    def test_accrual_omits_zero_and_uses_prior_position(self):
        self.assertEqual(accrue('2021-01', (0, 0), (1, 2), 0), {})
        self.assertEqual(accrue('2021-01', (1, 0), (0, 2), 300), {'2021-01/S': 300})
        self.assertEqual(accrue('2020-12', (60, 80), (250_000, 100_000), 0),
                         {'2020-12/A': 15_000_000, '2020-12/B': 8_000_000})

    def test_duplicate_and_unknown_amount_preserve_input(self):
        claims = {'2020-12/S': 399_880_000, '2020-12/B': 8_000_000}
        original = claims.copy()
        for confirmations, message in (
            (('2020-12/S', '2020-12/S'), '^STOP DUPLICATE_CONFIRMATION 2020-12/S'),
            (('2020-12/S', '2021-01/A'), '^STOP CLAIM_NOT_PENDING 2021-01/A'),
        ):
            with self.subTest(confirmations=confirmations), self.assertRaisesRegex(ValueError, message):
                release(0, claims, confirmations)
            self.assertEqual(claims, original)
        claims['2020-12/B'] = None
        with self.assertRaisesRegex(ValueError, '^UNKNOWN claims'):
            release(0, claims, ('2020-12/S',))
        self.assertIsNone(claims['2020-12/B'])
        self.assertEqual(claims['2020-12/S'], 399_880_000)

    def test_late_across_year_and_equal_amounts(self):
        claims = {'2020-12/B': 8_000_000, '2021-01/A': 8_000_000}
        cash, pending = release(5, claims, ())
        self.assertEqual((cash, pending), (5, claims))
        self.assertIsNot(pending, claims)
        cash, pending = release(cash, pending, ('2021-01/A',))
        self.assertEqual((cash, pending), (8_000_005, {'2020-12/B': 8_000_000}))
        with self.assertRaisesRegex(ValueError, '^STOP CLAIM_NOT_PENDING 2021-01/A'):
            release(cash, pending, ('2021-01/A',))
        self.assertEqual(release(cash, pending, ('2020-12/B',)), (16_000_005, {}))

    def test_invalid_inputs_distinguish_stop_and_unknown(self):
        for function, args, expected in (
            (accrue, (None, (1, 2), (1, 2), 0), '^UNKNOWN month'),
            (accrue, ('2020-1', (1, 2), (1, 2), 0), '^STOP INVALID_MONTH'),
            (accrue, ('2021-13', (1, 2), (1, 2), 0), '^STOP INVALID_MONTH'),
            (accrue, ('0000-01', (1, 2), (1, 2), 0), '^STOP INVALID_MONTH'),
            (accrue, ('2021-01', [1, 2], (1, 2), 0), '^STOP INVALID_VECTOR'),
            (accrue, ('2021-01', (True, 2), (1, 2), 0), '^STOP INVALID_AMOUNT'),
            (accrue, ('2021-01', (1, 2), (1, None), 0), '^UNKNOWN units'),
            (accrue, ('2021-01', (1, 2), (1, 2), None), '^UNKNOWN sale'),
            (accrue, ('2021-01', (1, 2), (1, 2), -1), '^STOP INVALID_AMOUNT'),
            (release, (None, {}, ()), '^UNKNOWN cash'),
            (release, (0, None, ()), '^UNKNOWN claims'),
            (release, (0, {}, None), '^UNKNOWN confirmed'),
            (release, (0, {}, []), '^STOP INVALID_CONFIRMATIONS'),
            (release, (0, {'2021-01/A': 0}, ()), '^STOP ZERO_CLAIM'),
            (release, (0, {'2021-01/A': True}, ()), '^STOP INVALID_AMOUNT'),
            (release, (0, {'2021-01/AA': 1}, ()), '^STOP INVALID_CLAIM_KEY'),
        ):
            with self.subTest(function=function.__name__, args=args), self.assertRaisesRegex(ValueError, expected):
                function(*args)


class TeachingTest(unittest.TestCase):
    def test_course_of_three_payments_and_failure_states(self):
        cases = call_examples()
        nominal = 422_880_000
        self.assertEqual([row['opening'] for row in cases[:4]], [0, 399_880_000, 414_880_000, 422_880_000])
        self.assertTrue(all(row['nominal'] == nominal for row in cases[:4]))
        by_key = {row['case']: row for row in cases}
        self.assertEqual(by_key['REPLAY_SALE_NEXT_YEAR']['status'], 'STOP')
        self.assertEqual(by_key['B_AMOUNT_UNKNOWN']['status'], 'UNKNOWN')
        self.assertEqual(by_key['B_AMOUNT_UNKNOWN']['claims']['2020-12/B'], None)
        self.assertEqual(by_key['EQUAL_AMOUNT_SEPARATE_KEYS']['pending'], {'2020-12/B': 8_000_000})

    def test_release_before_units_and_independence_of_future_edit(self):
        months = ('2020-12', '2021-01', '2021-02')
        rows = [dict(month=month, unit_a=250_000, unit_b=100_000) for month in months]
        observed = []

        def tracked_release(*args):
            observed.append('release')
            return release(*args)

        def tracked_units():
            for row in rows:
                observed.append(f'units {row["month"]}')
                yield row

        with patch('teaching.release', side_effect=tracked_release):
            trace, comparisons, _ = simulate(months, tracked_units())
        self.assertEqual(observed, [stage for month in months for stage in ('release', 'release', f'units {month}')])
        changed = [*rows[:2], {**rows[-1], 'unit_a': 0, 'unit_b': 0}]
        changed_trace, changed_comparisons, _ = simulate(months, changed)
        self.assertEqual(trace[:4], changed_trace[:4])
        self.assertEqual(comparisons[:2], changed_comparisons[:2])
        self.assertEqual(comparisons[-1]['full_opening_cash_micro'], changed_comparisons[-1]['full_opening_cash_micro'])
        self.assertNotEqual(comparisons[-1]['nominal_end_micro'], changed_comparisons[-1]['nominal_end_micro'])

    def test_pinned_teaching_totals_and_final_unpaid_claims(self):
        summary, tables, _ = calculate(ROOT)
        data = summary['teaching']
        self.assertEqual(len(tables['months']), 600)
        self.assertEqual(len(tables['cash_difference']), 300)
        self.assertEqual((data['openings_with_later_B'], data['largest_opening_cash_gap_micro']), (49, 8_000_000))
        for mode in ('FULL', 'DELAY_B'):
            result = data['modes'][mode]
            self.assertEqual(result['confirmed_keys'], 122)
            self.assertEqual(result['final_opening_cash_micro'], 10_724_120_000)
            self.assertEqual(result['final_nominal_micro'], 11_147_000_000)
            self.assertEqual(result['final_pending_claims_micro'],
                             {'2021-12/S': 399_880_000, '2021-12/A': 15_000_000, '2021-12/B': 8_000_000})


class ArchiveTest(unittest.TestCase):
    def test_sharp_overlap_endpoints(self):
        counts = {'missing': 12, 'exit_missing': 8, 'no_later': 5}
        self.assertEqual(local_overlap(counts), (1, 5))
        self.assertEqual(tuple(witness(counts, 1).values()), (1, 7, 4, 0))
        self.assertEqual(tuple(witness(counts, 5).values()), (5, 3, 0, 4))
        with self.assertRaisesRegex(ValueError, '^STOP INFEASIBLE_OVERLAP_WITNESS'):
            witness(counts, 0)

    def test_archive_disagreement_is_rejected(self):
        p = ROOT / 'research/hq_reviews/r104'
        with (p / 'shared/gaps.csv').open(encoding='utf-8') as file:
            rows = list(csv.DictReader(file))
        with (p / 'reference/lags.csv').open(encoding='utf-8') as file:
            lags = list(csv.DictReader(file))
        rows[0]['lag_sum'] = str(int(rows[0]['lag_sum']) + 1)
        with self.assertRaisesRegex(ValueError, '^STOP ARCHIVE_AGGREGATE_MISMATCH'):
            archive_study(rows, lags)

    def test_pinned_coverage_and_no_extrapolation(self):
        summary, tables, _ = calculate(ROOT)
        archive = summary['archive']
        self.assertEqual((archive['h60'], archive['missing'], archive['months_with_gap']), (113_429, 284, 169))
        self.assertEqual(tuple(archive['phase_and_exit'].values()), (55, 222, 0, 7))
        self.assertEqual((archive['top_five_year_gap_count'], archive['long_lags_with_later_mark']), (106, 119))
        self.assertEqual([row['exit_no_later'] for row in tables['overlap_bounds']], [48, 55, 49, 55, 55, 55, 55, 55])
        self.assertEqual(sum(row['exit_no_later_lower'] for row in tables['archive_years']), 55)
        self.assertEqual([row['months_outside_r104_projection'] for row in tables['archive_horizons']], [0, 120, 180, 300])
        self.assertTrue(all(row['h60_rows_for_target'] is None for row in tables['archive_horizons'][1:]))
        self.assertTrue(all(row['nominal_micro'] is None for row in tables['rights_bounds']))
        self.assertEqual(summary['long_account'], 'STOP')
