from pathlib import Path
import subprocess
import sys
import unittest

from flows import arrangement, extra_cells, held_loss_bounds
from study import bound_fields, selected_pairs, summarize_bounds, transition_rows
from run import calculate


ROOT = Path(__file__).resolve().parents[5]


def current(day, month, size, mask):
    return {'signal': day, 'return_month': month, 'x60': size, 'mask': mask}


def transition(first, second, *, retained, exits, lost_p, lost_x, arrivals):
    return {'signal': first['signal'], 'next_signal': second['signal'], 'retained': str(retained),
            'exits': str(exits), 'lost_p': str(lost_p), 'lost_x': str(lost_x), 'arrivals': str(arrivals)}


def small_calendar():
    a = current('2021-09-30', '2021-10', 10, 1)
    b = current('2021-10-29', '2021-11', 9, 0)
    c = current('2021-11-30', '2021-12', 11, 1)
    ab = transition(a, b, retained=6, exits=2, lost_p=1, lost_x=1, arrivals=3)
    bc = transition(b, c, retained=9, exits=0, lost_p=0, lost_x=0, arrivals=2)
    return [a, b, c], [ab, bc]


class BoundsTest(unittest.TestCase):
    def test_isolated_module_import(self):
        path = Path(__file__).with_name('flows.py')
        subprocess.run([sys.executable, '-I', '-B', '-c', '''
from importlib.util import module_from_spec, spec_from_file_location
import sys
spec = spec_from_file_location('r106_flows', sys.argv[1])
module = module_from_spec(spec)
spec.loader.exec_module(module)
assert module.held_loss_bounds(10, 7, 8) == (5, 7)
''', str(path)], check=True)

    def test_tight_conditions_and_attainment(self):
        self.assertEqual(held_loss_bounds(10, 7, 8), (5, 7))
        self.assertEqual(held_loss_bounds(10, 1, 8), (0, 1))
        self.assertEqual(held_loss_bounds(10, 0, 8), (0, 0))
        self.assertEqual(held_loss_bounds(10, 10, 8), (8, 8))
        self.assertEqual(held_loss_bounds(0, 0, 0), (0, 0))
        self.assertEqual(tuple(arrangement(10, 7, 8, 5).values()), (5, 3, 2, 0))
        self.assertEqual(tuple(arrangement(10, 7, 8, 7).values()), (7, 1, 0, 2))
        with self.assertRaisesRegex(ValueError, '^STOP INFEASIBLE_HOLDINGS_ARRANGEMENT'):
            arrangement(10, 7, 8, 4)

    def test_invalid_counts_and_infeasible_size(self):
        for args, reason in (((10, 4, 16), '^UNKNOWN HELD_EXCEEDS_X60'), ((None, 0, 8), '^UNKNOWN population'),
                             ((3, 4, 1), '^STOP DEPARTURES_EXCEED_POPULATION'),
                             ((3, True, 1), '^STOP INVALID_COUNT'), ((3.0, 2, 1), '^STOP INVALID_COUNT')):
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, reason):
                held_loss_bounds(*args)
        self.assertEqual(bound_fields(0, 0, 0, 8)['k8_status'], 'UNKNOWN')
        self.assertIsNone(bound_fields(0, 0, 0, 8)['k8_leaving_upper'])

    def test_extra_cross_table(self):
        self.assertEqual(tuple(extra_cells(24_879, 1277, 17_293, 972).values()), (972, 305, 16_321, 7281))
        self.assertEqual(sum(extra_cells(12, 8, 5, 1).values()), 12)
        with self.assertRaisesRegex(ValueError, '^STOP INCONSISTENT_EXTRA_OVERLAP'):
            extra_cells(12, 8, 5, 0)
        with self.assertRaisesRegex(ValueError, '^STOP INCONSISTENT_EXTRA_MARGINS'):
            extra_cells(5, 1, 6, 1)


class ArchiveTest(unittest.TestCase):
    def test_both_endpoints_and_terminal(self):
        coverage, pairs = small_calendar()
        rows = transition_rows(coverage, list(reversed(pairs)))
        self.assertEqual(len(selected_pairs(rows, coverage)), 2)
        self.assertEqual(len(selected_pairs(rows, coverage[1:])), 1)
        self.assertEqual(selected_pairs(rows, [coverage[0], coverage[-1]]), [])
        self.assertEqual(rows[0]['k8_leaving_lower'], 2)
        self.assertEqual(rows[0]['k8_leaving_upper'], 4)
        self.assertEqual(rows[0]['k8_exits_lower'], 0)
        self.assertEqual(rows[0]['k8_exits_upper'], 2)
        self.assertIsNone(rows[-1]['leaving'])
        self.assertEqual(rows[-1]['k8_status'], 'OUTSIDE_DECISION_WINDOW')
        self.assertIsNone(rows[-1]['both_mask'])
        measured = summarize_bounds(rows[:-1], 8)
        self.assertEqual((measured['leaving_positive_forced_pairs'], measured['leaving_guaranteed_zero_pairs']), (1, 1))
        self.assertEqual(summarize_bounds(rows[:-1], 16)['unknown_transitions_start_too_small'], 2)

    def test_missing_duplicate_and_wrong_population_rejected(self):
        coverage, pairs = small_calendar()
        for rows, reason in ((pairs[:1], '^STOP TRANSITION_KEYS_MISMATCH'),
                             (pairs + pairs[:1], '^STOP DUPLICATE_TRANSITION'),
                             ([{**pairs[0], 'retained': '7'}, pairs[1]], '^STOP X60_FLOW_RECONCILIATION'),
                             ([{**pairs[0], 'exits': ''}, pairs[1]], '^UNKNOWN ARCHIVE_COUNT')):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                transition_rows(coverage, rows)

    def test_pinned_four_windows_and_extra_coverage(self):
        summary, tables = calculate(ROOT)
        self.assertEqual(len(tables['flows']), 600)
        self.assertEqual(summary['terminal_signal']['x60'], 489)
        self.assertIsNone(summary['terminal_signal']['exits'])
        windows = [row for row in tables['windows'] if row['scope'] == 'ALL']
        self.assertEqual([row['transitions'] for row in windows], [299, 419, 479, 599])
        self.assertEqual([row['departures_total'] for row in windows], [569, 753, 890, 1084])
        self.assertEqual([row['exits'] for row in windows], [558, 731, 804, 879])
        self.assertEqual([row['lost_x'] for row in windows], [0, 0, 0, 0])
        self.assertEqual([row['zero_departure_transitions'] for row in windows], [68, 104, 113, 166])
        masks = [row for row in tables['windows'] if row['scope'] == 'FULL_MASK']
        self.assertEqual([row['transitions'] for row in masks], [299, 310, 310, 310])
        self.assertEqual([row['departures_total'] for row in masks], [569, 589, 589, 589])
        extras = [row for row in tables['extra_rights_checks'] if row['scope'] == 'ALL']
        self.assertEqual([row['extra_prior_spell'] for row in extras], [1277, 1527, 1906, 2164])
        self.assertEqual((extras[-1]['months_h60_unknown'], extras[-1]['x60_on_h60_unknown_months']), (38, 4588))
        self.assertEqual(summary['actual_receivable_amounts_and_dates'], 'UNKNOWN')
        self.assertEqual(summary['archive_account'], 'STOP')

    def test_pinned_holdings_bounds_and_maximum(self):
        summary, tables = calculate(ROOT)
        bounds = [row for row in tables['holdings_bounds'] if row['scope'] == 'ALL']
        for held, ceilings, exits in ((8, [568, 752, 888, 1053], [557, 730, 803, 849]),
                                      (16, [569, 753, 890, 1063], [558, 731, 804, 858])):
            selected = [row for row in bounds if row['held_in_start_x60'] == held]
            self.assertEqual([row['leaving_sum_upper'] for row in selected], ceilings)
            self.assertEqual([row['exits_sum_upper'] for row in selected], exits)
            self.assertTrue(all(row['leaving_sum_lower'] == 0 for row in selected))
            self.assertEqual(selected[-1]['unknown_transitions_start_too_small'], 27)
            self.assertEqual(selected[-1]['leaving_guaranteed_zero_pairs'], 139)
        longest = next(row for row in summary['windows'] if row['years'] == 50 and row['scope'] == 'ALL')
        self.assertEqual((longest['peak_departures'], longest['first_peak_departures_return_month']), (37, '1976-07'))
