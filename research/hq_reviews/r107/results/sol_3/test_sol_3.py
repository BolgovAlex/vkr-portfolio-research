from pathlib import Path
import subprocess
import sys
import unittest

from run import calculate
from study import breadth_axis, make_flows, summarize_window, window_study
from turnover import entry_counts, validate_pair


ROOT = Path(__file__).resolve().parents[5]


def pair_data():
    start = {1: 10, 12: 8, 61: 5, 62: 4}
    end = {1: 9, 12: 7, 61: 5, 62: 4}
    flow = {'retained': 7, 'arrivals': 2, 'lost1': 3, 'lost12': 2, 'lost61': 1, 'lost62': 1}
    return start, end, flow


def sample_breadth(ym, signal, month, counts, first, back):
    return {'ym': ym, 'signal': signal, 'return_month': month,
            **{f'n{k}': str(v) for k, v in counts.items()}, 'new_seen': str(first), 'back': str(back)}


class TurnoverTest(unittest.TestCase):
    def test_isolated_import_has_no_input_dependency(self):
        path = Path(__file__).with_name('turnover.py')
        subprocess.run([sys.executable, '-I', '-B', '-c', '''
from importlib.util import module_from_spec, spec_from_file_location
import sys
spec = spec_from_file_location('r107_turnover', sys.argv[1])
module = module_from_spec(spec)
spec.loader.exec_module(module)
assert module.entry_counts(1, 2, 2, 0, 2)['returns_after_prehistory'] == 1
''', str(path)], check=True)

    def test_reentry_differs_with_same_window(self):
        # В обоих случаях окно состоит из A, AB, A, AB
        prior_b = entry_counts(1, 2, 2, 0, 2)
        no_prior_b = entry_counts(1, 2, 2, 1, 1)
        self.assertEqual(prior_b['state_plus_arrivals'], 3)
        self.assertEqual(prior_b['returns_inside_window'], 1)
        self.assertEqual(no_prior_b['returns_inside_window'], 1)
        self.assertEqual(prior_b['returns_after_prehistory'], 1)
        self.assertEqual(no_prior_b['returns_after_prehistory'], 0)
        self.assertIsNone(entry_counts(1, 2, None, 1, 1)['returns_inside_window'])
        with self.assertRaisesRegex(ValueError, '^STOP INCONSISTENT_WINDOW_ENTRANTS'):
            entry_counts(1, 2, 4, 1, 1)
        with self.assertRaisesRegex(ValueError, '^STOP WINDOW_ARRIVALS_PARTITION'):
            entry_counts(1, 2, 2, 1, 2)

    def test_pair_depth_and_boundary_invariants(self):
        start, end, flow = pair_data()
        self.assertEqual(validate_pair(start, end, flow, 1, 1), 'OK')
        self.assertEqual(validate_pair(start, end, {**flow, 'lost61': None}, 1, 1), 'UNKNOWN')
        with self.assertRaisesRegex(ValueError, '^STOP INCONSISTENT_PAIR continuity_61_to_62'):
            validate_pair(start, {**end, 62: 3}, flow, 1, 1)
        with self.assertRaisesRegex(ValueError, '^STOP INCONSISTENT_PAIR entrant_partition'):
            validate_pair(start, end, flow, 0, 1)
        with self.assertRaisesRegex(ValueError, '^STOP INVALID_COUNT lost1'):
            validate_pair(start, end, {**flow, 'lost1': True}, 1, 1)


class StudyTest(unittest.TestCase):
    def test_missing_month_is_unknown_and_blocks_adjacent_pairs(self):
        start, end, observed = pair_data()
        a = sample_breadth('197112', '1971-12-31', '1972-01', start, 1, 0)
        b = sample_breadth('197201', '1972-01-31', '1972-02', end, 1, 1)
        change = {'ym': '197112', **{key: str(value) for key, value in observed.items()}}
        observed_rows = make_flows(breadth_axis([a, b]), [change])
        self.assertEqual(observed_rows[0]['status'], 'OK')
        self.assertEqual(observed_rows[0]['lost62'], 1)
        unknown_rows = make_flows(breadth_axis([a]), [change])
        self.assertEqual(unknown_rows[0]['status'], 'UNKNOWN')
        self.assertIsNone(unknown_rows[0]['lost62'])
        self.assertEqual(unknown_rows[0]['n62'], 4)
        self.assertIsNone(unknown_rows[1]['n1'])
        self.assertIsNone(unknown_rows[-1]['arrivals'])
        self.assertEqual(unknown_rows[-1]['status'], 'OUTSIDE_DECISION_WINDOW')
        data = breadth_axis([a])
        turnover, _ = window_study(data, unknown_rows, [])
        self.assertIsNone(turnover[-1]['lost'])
        self.assertEqual(turnover[-1]['pairs'], 599)

    def test_temporal_gate_and_order(self):
        start, end, _ = pair_data()
        a = sample_breadth('197112', '1971-12-31', '1972-01', start, 1, 0)
        b = sample_breadth('197201', '1972-01-31', '1972-02', end, 1, 1)
        for rows, reason in (([b, a], '^STOP DUPLICATE_OR_UNORDERED_MONTH'),
                             ([a, a], '^STOP DUPLICATE_OR_UNORDERED_MONTH'),
                             ([{**a, 'ym': '202112'}], '^STOP MONTH_OUTSIDE_APPROVED_AXIS')):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                breadth_axis(rows)
        with self.assertRaisesRegex(ValueError, '^STOP MONTH_OUTSIDE_APPROVED_AXIS'):
            make_flows(breadth_axis([a]), [{'ym': '202111'}])

    def test_first_state_is_excluded_from_inside_arrivals(self):
        a = {'ym': '199612', 'return_month': '1997-01', 'n1': 9, 'new_seen': 3, 'back': 2, 'row_status': 'OK'}
        b = {'ym': '199701', 'return_month': '1997-02', 'n1': 10, 'new_seen': 1, 'back': 1, 'row_status': 'OK'}
        change = {'arrivals': 2, 'lost1': 1, 'next_first_seen_in_panel': 1, 'next_returned_in_panel': 1,
                  'management_year_crossing': 0, 'status': 'OK'}
        control = {'first': 9, 'last': 10, 'unique_ids': 11, 'both_ends': 8, 'always': 8}
        result = summarize_window([a, b], [change], control)
        self.assertEqual(result['first_signal_back'], 2)
        self.assertEqual(result['arrivals'], 2)
        self.assertEqual(result['returns_inside_window'], 0)
        self.assertEqual(result['returns_after_prehistory'], 1)
        self.assertEqual(result['net_change'], 1)

    def test_pinned_window_and_yearly_controls(self):
        summary, tables = calculate(ROOT)
        self.assertEqual(len(tables['flows']), 600)
        self.assertEqual(len(tables['turnover']), 16)
        self.assertEqual(list(tables['turnover'][0]), ['years', 'depth', 'pairs', 'at_start', 'lost'])
        self.assertEqual([row['returns_inside_window'] for row in tables['entries']], [76, 149, 185, 250])
        self.assertEqual([row['returned_in_available_history'] for row in tables['entries']], [79, 155, 202, 253])
        self.assertEqual([row['returns_after_prehistory'] for row in tables['entries']], [3, 6, 17, 3])
        self.assertEqual([row['cross_management_year_pairs'] for row in tables['entries']], [24, 34, 39, 49])
        self.assertEqual(tables['flows'][299]['next_ym'], '199612')
        self.assertEqual(tables['entries'][0]['adjacent_pairs'], 299)
        self.assertEqual(summary['terminal_without_outgoing_pair']['n1'], 9444)
        self.assertIsNone(summary['terminal_without_outgoing_pair']['lost62'])
        self.assertEqual(len(tables['long_exits_by_year']), 25)
        self.assertEqual(tables['long_exits_by_year'][-1]['pairs'], 11)
        self.assertEqual(summary['long_history_departures_25y']['lost62'], 9886)
        self.assertEqual(summary['metadata_assumption_physical_end'], 'STOP')
        self.assertEqual(summary['actual_rights_and_amounts'], 'UNKNOWN')
