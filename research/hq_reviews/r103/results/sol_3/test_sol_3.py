import csv
from pathlib import Path
import subprocess
import sys
import unittest

from archive import ArchiveError, distance, look_ahead, outcomes_for, pools_by_signal, shift
from example import OPENING, RESERVE_MICRO, evidence, teaching_examples
from rights import accrue, available, register
from run import calculate, coverage_window


ROOT = Path(__file__).resolve().parents[5]


class RightsTest(unittest.TestCase):
    def test_isolated_import_as_hq_and_exact_calculation(self):
        path = Path(__file__).with_name('rights.py')
        subprocess.run([sys.executable, '-I', '-B', '-c', '''
from importlib.util import module_from_spec, spec_from_file_location
import sys
spec = spec_from_file_location('r103_rights', sys.argv[1])
module = module_from_spec(spec)
spec.loader.exec_module(module)
assert module.accrue((60, 80), (250000, 100000)) == 23000000
assert module.available(5, 399880000, 23000000) == 422880005
''', str(path)], check=True)

    def test_pinned_synthetic_units_directly_on_fixed_old_positions(self):
        with (ROOT / 'research/hq_reviews/r103/shared/test_later.csv').open(encoding='utf-8') as file:
            row = next(item for item in csv.DictReader(file) if item['month'] == '1997-12')
        units = int(row['unit_a']), int(row['unit_b'])
        self.assertEqual(accrue((60, 80), units), 23_000_000)
        self.assertEqual(accrue((40, 70), units), 17_000_000)
        self.assertEqual(accrue((0, 0), units), 0)
        self.assertEqual(available(0, 0, 0), 0)

    def test_missing_values_and_incorrect_shapes(self):
        for fn, args, expected in (
            (accrue, (None, (1, 2)), 'UNKNOWN old'),
            (accrue, ((1, None), (1, 2)), 'UNKNOWN old'),
            (accrue, ((1, 2), (1, None)), 'UNKNOWN units'),
            (available, (0, None, 0), 'UNKNOWN sale'),
            (available, (0, 0, None), 'UNKNOWN right'),
            (accrue, ([1, 2], (1, 2)), 'STOP INVALID_VECTOR'),
            (accrue, ((1,), (1, 2)), 'STOP INVALID_VECTOR'),
            (accrue, ((True, 1), (1, 2)), 'STOP INVALID_AMOUNT'),
            (accrue, ((1, 1), (-1, 2)), 'STOP INVALID_AMOUNT'),
            (available, (False, 0, 0), 'STOP INVALID_AMOUNT'),
            (available, (0, 0.0, 0), 'STOP INVALID_AMOUNT'),
            (register, (0, OPENING, 1), 'STOP INVALID_EVENTS'),
        ):
            with self.subTest(fn=fn.__name__, args=args), self.assertRaisesRegex(ValueError, '^' + expected):
                fn(*args)

    def test_duplicate_payment_and_no_early_advance(self):
        opening = '2021-01-05'
        accrual = evidence('right-b', 'ACCRUE', '2020-12-29', kind='RIGHT', amount=8_000_000, planned_on=None)
        credit = evidence('right-b', 'CREDIT', '2021-01-04')
        release = evidence('right-b', 'RELEASE', '2021-01-11')
        rows = [release, accrual, credit, dict(accrual), dict(credit)]
        result = register(12_000_000, opening, rows)
        self.assertEqual(result['available'], 12_000_000)
        self.assertEqual(result['open_right'], 0)
        self.assertEqual(result['credited_blocked'], 8_000_000)
        self.assertEqual(result['receipts'][0]['phase'], 'CREDITED_BLOCKED')
        self.assertEqual(register(12_000_000, opening, [accrual, credit]), result)
        self.assertEqual(register(12_000_000, '2021-01-11', [*rows, dict(release)])['available'], 20_000_000)
        with self.assertRaisesRegex(ValueError, '^STOP CONFLICTING_EVENT_ID'):
            register(0, opening, [accrual, {**accrual, 'amount': 7_000_000}])
        with self.assertRaisesRegex(ValueError, '^STOP INCONSISTENT_PHASE'):
            register(0, '2021-01-11', [accrual, release])
        with self.assertRaisesRegex(ValueError, '^STOP INCONSISTENT_PHASE'):
            register(0, opening, [accrual, credit, {**credit, 'id': 'another-credit'}])

    def test_exact_delay_and_commission_thresholds(self):
        summary, rows, thresholds, _ = teaching_examples()
        by_key = {(row['scenario'], row['opening']): row for row in rows}
        funds = summary['availability_at_open_micro']
        self.assertEqual(funds, {'FULL': 422_880_000, 'DELAY_RIGHT_B': 414_880_000, 'DELAY_SALE': 23_000_000,
                                 'DELAY_BOTH': 15_000_000, 'RIGHT_B_NO_PLAN': 414_880_000})
        self.assertEqual(by_key['FULL', '2021-01-04']['credited_blocked'], 422_880_000)
        self.assertEqual(by_key['DELAY_BOTH', OPENING]['open_sale'], 399_880_000)
        self.assertEqual(by_key['DELAY_BOTH', OPENING]['open_right'], 8_000_000)
        self.assertEqual(by_key['RIGHT_B_NO_PLAN', '2021-01-11']['open_without_plan'], 8_000_000)
        self.assertEqual(by_key['RIGHT_B_NO_PLAN', '2021-01-11']['unreleased_status'], 'UNKNOWN')
        self.assertEqual(RESERVE_MICRO, (10_013_003, 20_026_006))
        self.assertLess(funds['DELAY_RIGHT_B'], 42 * RESERVE_MICRO[0])
        self.assertLessEqual(42 * RESERVE_MICRO[0], funds['FULL'])
        self.assertLess(funds['DELAY_BOTH'], RESERVE_MICRO[1])
        self.assertLessEqual(RESERVE_MICRO[1], funds['DELAY_SALE'])
        self.assertEqual([row['max_a_plus_twice_b'] for row in thresholds], [42, 41, 2, 1, 41])


def history_fixture():
    days = [shift('1990-01', index) + '-23' for index in range(64)]
    calendar = dict.fromkeys(days, 1)
    snapshots = {day: {'TEST_A': ('SPELL_A', 1)} for day in days}
    after = {day: {'TEST_A': (end, end[:7] + '-01', 1, 1, 1, 1)} for day, end in zip(days, days[1:])}
    return days, calendar, snapshots, after


class ArchiveTest(unittest.TestCase):
    def test_lag_and_future_invariance(self):
        days, calendar, current, outcome = history_fixture()
        original = {row[0]: row[1:] for row in pools_by_signal(calendar, current, outcome)}
        self.assertEqual(original[days[60]][-2:], (None, 'HISTORY_SLICE_UNKNOWN'))
        self.assertEqual(original[days[61]][-2:], ({'TEST_A'}, 'OK'))
        changed = dict(outcome)
        for date_index in (60, 61, 62):
            day = days[date_index]
            end, next_day, _, _, _, _ = outcome[day]['TEST_A']
            changed[day] = {'TEST_A': (end, next_day, 0, 0, 0, 0)}
        amended = {row[0]: row[1:] for row in pools_by_signal(calendar, current, changed)}
        self.assertEqual(amended[days[61]], original[days[61]])
        self.assertEqual(amended[days[62]][0], {'TEST_A'})
        self.assertEqual(amended[days[62]][-2:], (set(), 'OK'))
        changed[days[59]] = {'TEST_A': (days[61], days[61][:7] + '-01', 1, 1, 1, 1)}
        with self.assertRaisesRegex(ArchiveError, 'HISTORY_END_NOT_BEFORE_SIGNAL'):
            list(pools_by_signal(calendar, current, changed))

    def test_new_spell_and_missing_history(self):
        days, calendar, current, outcome = history_fixture()
        current[days[61]] = {'TEST_A': ('SPELL_B', 1)}
        changed = {row[0]: row[1:] for row in pools_by_signal(calendar, current, outcome)}
        self.assertEqual(changed[days[61]], ({'TEST_A'}, set(), set(), 'OK'))
        calendar[days[0]] = None
        changed = {row[0]: row[1:] for row in pools_by_signal(calendar, current, outcome)}
        self.assertEqual(changed[days[61]][-2:], (None, 'HISTORY_SLICE_UNKNOWN'))

    def test_censoring_and_missing_flags(self):
        appearances = {'TEST_A': [('2020-12-31', 'OLD'), ('2021-01-29', 'NEW')]}
        self.assertEqual(look_ahead('TEST_A', '2021-01-29', appearances, '2021-12-31'),
                         ('2021-01-29', 'NEW', 0, 0, 0, 1))
        self.assertEqual(look_ahead('TEST_A', '2021-12-31', appearances, '2021-12-31'), ('', '', None, 0, 1, None))
        self.assertEqual(distance('2020-12-31', '2021-01-29'), 1)
        masked = ('2021-01-29', '2021-01-04', None, 1, 1, 0)
        self.assertEqual(outcomes_for({'TEST_A'}, {'TEST_A': masked}), (1, None, None, 0, 1))
        self.assertEqual(outcomes_for({'TEST_A'}, {}), (None, None, None, 1, 1))
        self.assertEqual(coverage_window([{'h60': None, 'h60_no_end': None}], 'h60'), 'UNKNOWN')
        self.assertEqual(coverage_window([{'h60': 9, 'h60_no_end': 0}], 'h60'), 'CLEAN')
        self.assertEqual(coverage_window([{'h60': 0, 'h60_no_end': 0}], 'h60'), 'EMPTY_POOL')

    def test_pinned_views_and_four_window_denominators(self):
        summary, tables, _ = calculate(ROOT)
        self.assertEqual(len(tables['months']), 600)
        self.assertEqual(list(tables['months'][0])[:12], ['signal', 'return_month', 'rows', 'p', 'h60', 'exits', 'p_exits',
                                                        'p_no_end', 'p_exit_no_end', 'h60_exits', 'h60_no_end', 'h60_exit_no_end'])
        self.assertEqual(sum(row['h60'] is None for row in tables['months']), 38)
        self.assertTrue(all(row['h60_exit_no_end'] is None for row in tables['months'] if row['h60'] is None))
        self.assertEqual(len(tables['exits']), 1206)
        self.assertEqual(summary['archive_account'], 'STOP')
        self.assertEqual([row['p_exit_no_end'] for row in tables['horizons']], [356, 439, 504, 526])
        self.assertEqual([row['h60_known_exit_no_end'] for row in tables['horizons']], [277, 339, 381, 392])
        unrestricted = [row for row in tables['window_summary'] if row['mask_scope'] == 'ALL']
        self.assertEqual([row['windows'] for row in unrestricted], [289, 409, 469, 589])
        self.assertEqual([row['p_clean'] for row in unrestricted], [0, 0, 0, 1])
        self.assertEqual([row['h60_clean'] for row in unrestricted], [0, 9, 9, 10])
        self.assertEqual(sum(row['both_clean'] for row in tables['window_summary']), 0)
