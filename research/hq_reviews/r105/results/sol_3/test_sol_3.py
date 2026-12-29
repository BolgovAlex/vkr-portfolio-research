import csv
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from archive import conditional_bounds, exit_months
from rights import accrue, release
from run import calculate, load_fixture
from teaching import actual_fixture_exit, right_on_sale_step, tape


ROOT = Path(__file__).resolve().parents[5]


class RightsTest(unittest.TestCase):
    def test_isolated_import_and_hq_example(self):
        path = Path(__file__).with_name('rights.py')
        subprocess.run([sys.executable, '-I', '-B', '-c', '''
from importlib.util import module_from_spec, spec_from_file_location
from inspect import signature
import sys
spec = spec_from_file_location('r105_rights', sys.argv[1])
m = module_from_spec(spec)
spec.loader.exec_module(m)
assert list(signature(m.accrue).parameters) == ['step', 'old', 'units', 'sales']
assert list(signature(m.release).parameters) == ['step', 'cash', 'claims', 'mode']
claims = m.accrue(0, {'T000': 40}, {'T000': 50000}, {'T000': 399880000})
assert claims == {'000/D/T000': 2000000, '000/S/T000': 399880000}
assert m.release(1, 0, claims, 'EVEN') == (399880000, {'000/D/T000': 2000000})
''', str(path)], check=True)

    def test_prior_only_and_sorted_output(self):
        old = {'T003': 10, 'T000': 40}
        units = {'T004': None, 'T003': 80_000, 'T000': 50_000}
        sales = {'T003': 0, 'T000': 399_880_000}
        result = accrue(0, old, units, sales)
        self.assertEqual(list(result), ['000/D/T000', '000/D/T003', '000/S/T000'])
        self.assertEqual(result, {'000/D/T000': 2_000_000, '000/D/T003': 800_000, '000/S/T000': 399_880_000})
        self.assertEqual(accrue(0, {}, {'T004': None}, {}), {})
        self.assertEqual(accrue(0, {}, None, {}), {})
        self.assertEqual(old, {'T003': 10, 'T000': 40})
        self.assertIsNone(units['T004'])

    def test_no_double_release_and_late_confirmation(self):
        claims = {'000/S/T000': 500, '000/D/T001': 200, '000/D/T000': 100}
        initial = dict(claims)
        cash, pending = release(1, 17, claims, 'EVEN')
        self.assertEqual((cash, pending), (717, {'000/D/T000': 100}))
        self.assertEqual(release(1, cash, pending, 'EVEN'), (717, pending))
        cash, pending = release(2, cash, pending, 'EVEN')
        self.assertEqual((cash, pending), (817, {}))
        self.assertEqual(release(3, cash, pending, 'EVEN'), (817, {}))
        self.assertEqual(release(12, 17, claims, 'EVEN'), (817, {}))
        self.assertEqual(release(1, 17, dict(reversed(list(claims.items()))), 'NEXT'), (817, {}))
        self.assertEqual(claims, initial)

    def test_claim_and_security_key_formats(self):
        for key in ('00/D/T000', '000/A/T000', '000/D/T600', '600/D/T000', '０００/D/T000', '000/S/T000/0', 0):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, '^STOP INVALID_CLAIM_KEY'):
                release(1, 0, {key: 1}, 'NEXT')
        for key in ('T00', 'T600', 'T٠٠١', 't001'):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, '^STOP INVALID_SECURITY_KEY'):
                accrue(0, {key: 1}, {}, {})
        for key in ('001/S/T000', '002/D/T000'):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, '^STOP CLAIM_FROM_CURRENT_OR_FUTURE_STEP'):
                release(1, 0, {key: 1}, 'EVEN')

    def test_stop_unknown_and_final_step(self):
        for function, args, expected in (
            (accrue, (None, {}, {}, {}), '^UNKNOWN step'),
            (accrue, (True, {}, {}, {}), '^STOP INVALID_AMOUNT'),
            (accrue, (600, {}, {}, {}), '^STOP INVALID_STEP'),
            (accrue, (0, {'T000': 0}, {'T000': 1}, {}), '^STOP ZERO_POSITION'),
            (accrue, (0, {'T000': 40}, {}, {}), '^UNKNOWN units'),
            (accrue, (0, {'T000': 40}, {'T000': None}, {}), '^UNKNOWN units'),
            (accrue, (0, {'T000': 40}, {'T000': 1.0}, {}), '^STOP INVALID_AMOUNT'),
            (accrue, (0, {}, {}, {'T000': None}), '^UNKNOWN sales'),
            (release, (1, 0, {'000/D/T000': None}, 'EVEN'), '^UNKNOWN claims'),
            (release, (1, 0, {'000/D/T000': 0}, 'EVEN'), '^STOP ZERO_CLAIM'),
            (release, (1, 0, {}, None), '^UNKNOWN mode'),
            (release, (1, 0, {}, 'OTHER'), '^STOP INVALID_MODE'),
            (release, (600, 0, {}, 'NEXT'), '^STOP INVALID_STEP'),
        ):
            with self.subTest(function=function.__name__, args=args), self.assertRaisesRegex(ValueError, expected):
                function(*args)
        end = accrue(599, {'T001': 30}, {'T001': 60_000}, {'T000': 399_880_000})
        self.assertEqual(end, {'599/D/T001': 1_800_000, '599/S/T000': 399_880_000})


class TeachingTest(unittest.TestCase):
    def test_known_fixture_transition_and_old_right_after_sale(self):
        fixture = load_fixture(ROOT)
        outcome = actual_fixture_exit(fixture)
        self.assertTrue(outcome['active_on_step_0'])
        self.assertFalse(outcome['active_on_step_1'])
        self.assertEqual(outcome['sale_limit_cents'], outcome['sale_price_cents'])
        self.assertEqual(outcome['sale_net_micro'], 287_513_720)
        even = outcome['states'][1]
        self.assertEqual(even['position_after_sale'], {})
        self.assertEqual(even['claims_after_sale']['000/D/T000'], 2_000_000)
        self.assertEqual(even['next_opening_cash_micro'], 289_513_720)
        direct = right_on_sale_step(fixture)
        self.assertEqual(direct['claims_created_on_sale_step']['003/D/T000'], 2_000_000)
        self.assertEqual(direct['position_after_sale'], {})
        self.assertEqual(direct['pending_on_step_4'], {'003/D/T000': 2_000_000})
        self.assertEqual(direct['opening_step_5_micro'] - direct['opening_step_4_micro'], 2_000_000)

    def test_future_units_do_not_affect_opening(self):
        fixture = load_fixture(ROOT)
        original = fixture.outcome
        steps_seen = []

        def tracked_release(step, *args):
            if step < 3:
                steps_seen.append((step, 'release'))
            return release(step, *args)

        def changed_units(step):
            if step < 3:
                steps_seen.append((step, 'outcome'))
            data = original(step)
            if step == 2:
                data['units']['T001'] = 1
            return data

        _, baseline, _ = tape(fixture)
        with patch.object(fixture, 'outcome', side_effect=changed_units), patch('teaching.release', side_effect=tracked_release):
            _, changed, _ = tape(fixture)
        self.assertEqual(steps_seen, [(step, phase) for step in range(3) for phase in ('release', 'release', 'outcome')])
        self.assertEqual(changed[:2], baseline[:2])
        self.assertEqual(changed[2]['next_cash_micro'], baseline[2]['next_cash_micro'])
        self.assertNotEqual(changed[2]['end_nominal_micro'], baseline[2]['end_nominal_micro'])

    def test_pinned_payments_and_no_extra_opening(self):
        summary, tables, _ = calculate(ROOT)
        teaching = summary['teaching']
        self.assertEqual(len(tables['steps']), 1200)
        self.assertEqual(len(tables['cash_difference']), 600)
        self.assertEqual((teaching['different_openings'], teaching['opening_cash_gap_max_micro']), (400, 2_000_000))
        cases = teaching['modes']
        self.assertEqual(cases['NEXT']['opening_cash_at_599_micro'], 1_997_960_000)
        self.assertEqual(cases['EVEN']['opening_cash_at_599_micro'], 1_996_560_000)
        self.assertEqual(cases['EVEN']['end_claims_micro']['598/D/T002'], 1_400_000)
        self.assertEqual(cases['NEXT']['end_claims_micro']['599/S/T000'], 399_880_000)
        self.assertEqual(cases['EVEN']['end_claims_micro']['599/S/T000'], 399_880_000)
        self.assertEqual(cases['NEXT']['end_nominal_micro'], cases['EVEN']['end_nominal_micro'])


class ArchiveTest(unittest.TestCase):
    def test_terminal_row_with_and_without_independent_check(self):
        with (ROOT / 'research/hq_reviews/r105/shared/flows.csv').open(encoding='utf-8') as file:
            flows = list(csv.DictReader(file))
        with (ROOT / 'research/hq_reviews/r104/shared/gaps.csv').open(encoding='utf-8') as file:
            terminal = next(row for row in csv.DictReader(file) if row['return_month'] == '2021-12')
        months = exit_months(flows, terminal)
        self.assertIsNone(months[-1]['paired_exit_no_close'])
        self.assertEqual((months[-1]['exit_with_close'], months[-1]['exit_no_close']), (3, 1))
        with self.assertRaisesRegex(ValueError, '^STOP TERMINAL_GAP_DENOMINATOR_MISMATCH'):
            exit_months(flows, {**terminal, 'missing': '0'})
        altered = [*flows[:-1], {**flows[-1], 'exit': '4'}]
        with self.assertRaisesRegex(ValueError, '^STOP TERMINAL_ROW_HAS_NEXT_SIGNAL_FIELDS'):
            exit_months(altered, terminal)

    def test_pinned_archive_denominators(self):
        summary, tables, _ = calculate(ROOT)
        adjacent, terminal, total = tables['archive_boundary']
        self.assertEqual((adjacent['adjacent_pairs'], adjacent['h60'], adjacent['exits']), (299, 113_024, 489))
        self.assertEqual((adjacent['exit_no_close'], adjacent['exit_with_close']), (276, 213))
        self.assertEqual((terminal['adjacent_pairs'], terminal['h60'], terminal['exits']), (0, 405, 4))
        self.assertIsNone(terminal['paired_exits'])
        self.assertEqual((total['h60'], total['no_close'], total['exits']), (113_429, 284, 493))
        self.assertEqual((total['exit_no_close'], total['exit_with_close']), (277, 216))
        self.assertEqual(len(tables['archive_years']), 25)
        self.assertEqual(summary['archive']['archive_account'], 'STOP')

    def test_symbolic_price_and_timing_bounds(self):
        unknown = conditional_bounds(40, 0, None, 1, None, None)
        self.assertIsNone(unknown['nominal_upper_micro'])
        self.assertIsNone(unknown['available_upper_micro'])
        self.assertEqual(tuple(conditional_bounds(0, 0, None, 1, None, None).values()), (0, 0, 0, 0, 0, 0))
        early, middle, late = (conditional_bounds(40, 50_000, 150_000, step, 2, 4) for step in (1, 3, 4))
        self.assertEqual(tuple(early.values()), (2_000_000, 6_000_000, 0, 0, 2_000_000, 6_000_000))
        self.assertEqual(tuple(middle.values()), (2_000_000, 6_000_000, 0, 6_000_000, 0, 6_000_000))
        self.assertEqual(tuple(late.values()), (2_000_000, 6_000_000, 2_000_000, 6_000_000, 0, 0))
