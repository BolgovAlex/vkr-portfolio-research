from pathlib import Path
import subprocess
import sys
import unittest

from flows import blank_bounds, classify_full, holdings_witness, overlap_bounds
from run import calculate
from study import make_flows, summarize_basket


ROOT = Path(__file__).resolve().parents[5]


def toy_pair():
    first = {'signal': '2020-11-30', 'return_month': '2020-12', 'n': 10, 'positive': 10,
             'negative': 0, 'zero': 0, 'blank': 0, 'full': 8, 'status': 'OK'}
    second = {'signal': '2020-12-31', 'return_month': '2021-01', 'n': 9, 'positive': 6,
              'negative': 2, 'zero': 0, 'blank': 1, 'full': 4, 'status': 'OK'}
    change = {'kept': 7, 'swap': 1, 'absent': 1, 'unknown_code': 1, 'excluded': 1, 'entered': 2,
              'off_positive': 1, 'kept_positive': 5,
              'full_kept': 3, 'full_broken': 2, 'full_absent': 1, 'full_unknown': 1, 'full_excluded': 1,
              'full_no_positive': 3, 'full_exit_positive': 1}
    return first, second, change


def csv_change(first, second, change):
    return {'signal': first['signal'], 'next_signal': second['signal'], **{key: str(value) for key, value in change.items()}}


class FlowTest(unittest.TestCase):
    def test_isolated_public_module(self):
        path = Path(__file__).with_name('flows.py')
        subprocess.run([sys.executable, '-I', '-B', '-c', '''
from importlib.util import module_from_spec, spec_from_file_location
import sys
spec = spec_from_file_location('r108_flows', sys.argv[1])
module = module_from_spec(spec)
spec.loader.exec_module(module)
assert module.overlap_bounds(8, 3, 6) == (1, 3)
''', str(path)], check=True)

    def test_bounds_and_attaining_holdings(self):
        _, _, change = toy_pair()
        cells = classify_full(8, {key: value for key, value in change.items() if key.startswith('full_')})
        self.assertEqual(overlap_bounds(8, 3, 6), (1, 3))
        self.assertEqual(overlap_bounds(8, 0, 6), (0, 0))
        self.assertEqual(overlap_bounds(8, 3, 8), (3, 3))
        self.assertEqual(overlap_bounds(0, 0, 0), (0, 0))
        self.assertEqual(tuple(holdings_witness(cells, 6, 1).values()), (3, 1, 1, 1, 0, 0))
        self.assertEqual(tuple(holdings_witness(cells, 6, 3).values()), (3, 0, 0, 1, 1, 1))
        with self.assertRaisesRegex(ValueError, '^STOP INFEASIBLE_HOLDINGS_WITNESS'):
            holdings_witness(cells, 6, 0)
        with self.assertRaisesRegex(ValueError, '^UNKNOWN HELD_EXCEEDS_TOTAL'):
            overlap_bounds(7, 3, 8)
        with self.assertRaisesRegex(ValueError, '^UNKNOWN total'):
            overlap_bounds(None, 0, 8)
        with self.assertRaisesRegex(ValueError, '^STOP INVALID_COUNT marked'):
            overlap_bounds(8, True, 6)

    def test_price_cross_table_and_sharp_missing_field_bounds(self):
        _, _, change = toy_pair()
        fields = {key: value for key, value in change.items() if key.startswith('full_')}
        cells = classify_full(8, fields)
        self.assertEqual(tuple(cells.values()), (3, 1, 1, 1, 1, 1))
        result = blank_bounds(cells, 2, 0, 1)
        self.assertEqual(tuple(result.values()), (0, 1, 0, 1, 1, 3))
        self.assertEqual(blank_bounds(cells, 0, 0, 1)['broken_blank_lower'], 1)
        with self.assertRaisesRegex(ValueError, '^STOP FULL_NO_POSITIVE_MISMATCH'):
            classify_full(8, {**fields, 'full_no_positive': 0})
        with self.assertRaisesRegex(ValueError, '^STOP FULL_EXIT_POSITIVE_EXCEEDS_OBSERVED_ROWS'):
            classify_full(8, {**fields, 'full_exit_positive': 3})
        with self.assertRaisesRegex(ValueError, '^STOP BROKEN_NONPOSITIVE_EXCEEDS_NEXT_CANDIDATES'):
            blank_bounds(cells, 0, 0, 0)


class CalendarTest(unittest.TestCase):
    def test_cross_year_satisfies_both_axes_and_last_signal_remains_open(self):
        first, second, change = toy_pair()
        rows = make_flows([first, second], [csv_change(first, second, change)])
        out = rows[0]
        self.assertEqual((out['year_crossing'], out['full_off_candidates'], out['new_full']), (1, 3, 1))
        self.assertEqual((out['unknown_code_positive_lower'], out['unknown_code_positive_upper']), (0, 1))
        self.assertEqual((out['base_kept_positive'], out['kept_positive']), (5, 3))
        self.assertEqual(out['k8_no_positive_lower'], 3)
        self.assertEqual(out['k8_no_positive_upper'], 3)
        self.assertEqual(out['k16_status'], 'UNKNOWN')
        self.assertIsNone(out['k16_no_positive_upper'])
        self.assertEqual(rows[-1]['status'], 'OUTSIDE_DECISION_WINDOW')
        self.assertIsNone(rows[-1]['full_no_positive'])
        self.assertIsNone(rows[-1]['next_signal'])

    def test_unknown_month_and_bad_partition(self):
        first, second, change = toy_pair()
        supplied = csv_change(first, second, change)
        pair = make_flows([first, {**second, 'status': 'UNKNOWN'}], [supplied])[0]
        self.assertEqual(pair['status'], 'UNKNOWN')
        self.assertEqual(pair['initial_full'], 8)
        self.assertIsNone(pair['off_positive'])
        self.assertIsNone(pair['k8_no_positive_upper'])
        self.assertIsNone(summarize_basket([pair], 8)['no_positive_sum_upper'])
        with self.assertRaisesRegex(ValueError, '^STOP INVALID_PAIR_CALENDAR'):
            make_flows([first, second], [supplied, supplied])
        with self.assertRaisesRegex(ValueError, '^STOP CANDIDATE_FLOW_RECONCILIATION'):
            make_flows([first, second], [{**supplied, 'entered': '3'}])

    def test_pinned_four_windows_and_exact_fields(self):
        summary, tables = calculate(ROOT)
        rows = tables['transitions']
        self.assertEqual(len(tables['flows']), 600)
        self.assertEqual(list(rows[0]), ['years', 'transitions', 'initial_full', 'full_kept', 'full_broken',
                                         'full_absent', 'full_unknown', 'full_excluded', 'full_no_positive',
                                         'full_exit_positive'])
        self.assertEqual([row['transitions'] for row in rows], [299, 419, 479, 599])
        self.assertEqual([row['initial_full'] for row in rows], [965_185, 1_217_636, 1_304_235, 1_427_894])
        self.assertEqual([row['full_no_positive'] for row in rows], [6512, 7736, 8140, 8436])
        self.assertEqual([row['full_exit_positive'] for row in rows], [81, 99, 101, 104])
        self.assertEqual([row['full_off_no_positive'] for row in tables['transition_details']], [5893, 6808, 7073, 7214])
        self.assertEqual([row['broken_blank_upper'] for row in tables['transition_details']], [445, 747, 886, 1033])
        self.assertEqual([row['year_crossings'] for row in tables['transition_details']], [24, 34, 39, 49])
        self.assertEqual(summary['terminal_without_outgoing_pair']['initial_full'], 3371)
        self.assertEqual(summary['archive_account'], 'STOP')
        self.assertEqual(summary['actual_cash_amounts_and_dates'], 'UNKNOWN')

    def test_pinned_baskets_maxima_and_witnesses(self):
        _, tables = calculate(ROOT)
        rows = [row for row in tables['baskets'] if row['years'] == 50]
        self.assertEqual([row['no_positive_sum_upper'] for row in rows], [3840, 6330, 8426, 8436])
        self.assertEqual([row['off_no_positive_sum_upper'] for row in rows], [3489, 5654, 7212, 7214])
        self.assertTrue(all(row['no_positive_sum_lower'] == 0 for row in rows))
        self.assertTrue(all(row['zero_gap_guaranteed_pairs'] == 14 for row in rows))
        peak = [row for row in tables['peaks'] if row['years'] == 50 and row['metric'] == 'full_no_positive']
        self.assertEqual([(row['return_month'], row['count']) for row in peak], [('1999-07', 53), ('2000-12', 53)])
        self.assertEqual(tables['attaining_baskets'][-1]['held_no_positive'], 53)
        self.assertEqual(tables['attaining_baskets'][-1]['kept_positive'], 47)
