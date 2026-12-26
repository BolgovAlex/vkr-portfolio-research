"""Проверки фаз и точных сумм нового дивидендного календаря"""

import csv
import sys
import tempfile
import types
import unittest
from collections import Counter
from fractions import Fraction as F
from pathlib import Path
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
run = types.ModuleType('r47_sol_3_run_test')
run.__file__ = str(HERE / 'run.py')
sys.modules[run.__name__] = run
exec(compile((HERE / 'run.py').read_bytes(), run.__file__, 'exec'), run.__dict__)

RECEIPTS = ('model', 'payout', 'date', 'accrued_usd', 'paid_usd', 'open_usd', 'available_next_usd', 'scope')
PAYOUTS = {'PLAN', 'DELAY_001', 'DELAY_010', 'DELAY_011', 'DELAY_100', 'DELAY_101', 'DELAY_110', 'DELAY_ALL'}


class CalendarUnitTests(unittest.TestCase):
    def setUp(self):
        self.calendar = run.SessionCalendar(('2020-01-03', '2020-01-06', '2020-01-07'), '2020-01-03', '2020-01-07')
        self.event = run.Event('TEST.A', '2020-01-03', '2020-01-04', F('0.55'))
        self.key = ('H', 'TEST.A', '2020-01-03')
        self.approved = frozenset({self.key})

    def test_entitlement_survives_full_exit_and_releases_at_next_open(self):
        original = run.DividendState('H', 'MODEL')
        holdings = {'TEST.A': 7}
        state, new = run.accrue_before_trades(original, '2020-01-03', holdings, [self.event])
        holdings['TEST.A'] = 0
        self.assertEqual((new[0].quantity, new[0].amount), (7, F('3.85')))
        self.assertEqual(self.calendar.first_close(new[0].planned), '2020-01-06')
        for day, calendar, approved in (('2020-01-03', self.calendar, self.approved),
                                        ('2020-01-06', None, self.approved),
                                        ('2020-01-06', self.calendar, frozenset())):
            with self.subTest(day=day, calendar=calendar, approved=approved):
                self.assertEqual(run.close_modeled(state, day, calendar, approved), (state, ()))
        after, payments = run.close_modeled(state, '2020-01-06', self.calendar, self.approved)
        self.assertEqual(payments[0].right.key, self.key)
        self.assertEqual(len(after.open_rights), 0)
        self.assertEqual(run.available_at_open(after, '2020-01-06', self.calendar), 0)
        self.assertEqual(run.available_at_open(after, '2020-01-07', self.calendar), F('3.85'))
        self.assertEqual(run.close_modeled(after, '2020-01-06', self.calendar, self.approved), (after, ()))
        self.assertEqual(state.open_rights, new)
        self.assertEqual(original.open_rights, ())
        with self.assertRaisesRegex(run.Refusal, 'STOP: state:duplicate_or_foreign_right'):
            run.accrue_before_trades(after, '2020-01-03', holdings, [self.event])

    def test_unknown_plan_calendar_or_confirmation_produces_no_cash(self):
        no_plan = run.Event('TEST.A', '2020-01-03', None, F('0.55'))
        initial = run.DividendState('H', 'MODEL')
        state, _ = run.accrue_before_trades(initial, '2020-01-03', {'TEST.A': 7}, [no_plan])
        after, paid = run.close_modeled(state, '2020-01-06', self.calendar, self.approved)
        self.assertEqual(paid, ())
        self.assertEqual(after, state)
        self.assertEqual(run.modeled_available_next(after), 0)
        noncovered = run.SessionCalendar(('2020-01-06', '2020-01-07'), '2020-01-06', '2020-01-07')
        self.assertIsNone(noncovered.first_close('2020-01-04'))
        self.assertEqual(run.available_at_open(state, '2020-01-06', None), 0)

    def test_confirmed_receipt_requires_account_proof_and_spendable_opening(self):
        initial = run.DividendState('H', 'CONFIRMED')
        state, _ = run.accrue_before_trades(initial, '2020-01-03', {'TEST.A': 7}, [self.event])
        for evidence_ref, spendable in (('', '2020-01-07'), ('synthetic:account-H', None),
                                         ('synthetic:account-H', '2020-01-08')):
            proof = run.ReceiptProof(self.key, F('3.85'), '2020-01-06', spendable, evidence_ref)
            self.assertEqual(run.confirm_receipt(state, self.calendar, proof), state)
        early = run.ReceiptProof(self.key, F('3.85'), '2020-01-06', '2020-01-06', 'synthetic:account-H')
        with self.assertRaisesRegex(run.Refusal, 'STOP: payment:conflicting_amount_or_phase'):
            run.confirm_receipt(state, self.calendar, early)
        proof = run.ReceiptProof(self.key, F('3.85'), '2020-01-06', '2020-01-07', 'synthetic:account-H')
        confirmed = run.confirm_receipt(state, self.calendar, proof)
        self.assertEqual(run.available_at_open(confirmed, '2020-01-06', self.calendar), 0)
        self.assertEqual(run.available_at_open(confirmed, '2020-01-07', self.calendar), F('3.85'))
        with self.assertRaisesRegex(run.Refusal, 'STOP: payment:closed_or_unknown_right'):
            run.confirm_receipt(confirmed, self.calendar, proof)
        with self.assertRaisesRegex(run.Refusal, 'STOP: payment:modeled_next_only'):
            run.modeled_available_next(confirmed)

    def test_zero_key_is_removed_only_on_its_approved_close(self):
        state, new = run.accrue_before_trades(run.DividendState('H', 'MODEL'), '2020-01-03', {}, [self.event])
        self.assertEqual((len(state.open_rights), new[0].amount), (1, 0))
        after, payments = run.close_modeled(state, '2020-01-06', self.calendar, self.approved)
        self.assertEqual(len(after.open_rights), 0)
        self.assertEqual((len(payments), run.modeled_available_next(after)), (1, 0))


class ArchiveAndPreparationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files = run.read_pinned(ROOT)
        cls.tables = run.prepare(cls.files)

    def test_receipts_cover_22_sessions_and_initial_state_in_eight_cases(self):
        fields, rows = self.tables['receipts.csv']
        self.assertEqual(fields, RECEIPTS)
        self.assertEqual(len(rows), 552)
        self.assertEqual({r['payout'] for r in rows}, PAYOUTS)
        self.assertEqual(len({(r['model'], r['payout'], r['date']) for r in rows}), 552)
        self.assertEqual(Counter(r['scope'] for r in rows), {'ARCHIVE_R21': 552})
        for r in rows:
            if r['date'] == '2019-12-31':
                self.assertEqual(tuple(r[k] for k in RECEIPTS[3:7]), ('0', '0', '0', '0'))
        initial_ex = [r for r in rows if r['date'] == '2020-01-02']
        self.assertEqual({r['accrued_usd'] for r in initial_ex}, {'0'})

    def test_before_second_reserve_is_distinct_from_final_close(self):
        cases = {(r['model'], r['payout']): r for r in self.tables['payout_cases.csv'][1]}
        final = {'H': ('99.2', '71.92', '171.12'), 'B': ('20.48', '72.54', '93.02'), 'M': ('100.43', '72.54', '172.97')}
        for model, (paid, open_plan, open_delayed) in final.items():
            plan, delay = cases[(model, 'PLAN')], cases[(model, 'DELAY_ALL')]
            self.assertEqual((plan['available_for_second_reserve_usd'], plan['available_at_second_open_usd']), ('20.48', '20.48'))
            self.assertEqual((plan['available_after_archive_next_open_usd'], plan['open_usd'], plan['open_count']), (paid, open_plan, '2'))
            self.assertEqual((delay['available_for_second_reserve_usd'], delay['available_after_archive_next_open_usd'],
                              delay['open_usd'], delay['open_count']), ('0', '0', open_delayed, '5'))
        effects = self.tables['delay_effects.csv'][1]
        strongest = {r['security_id'] for r in effects if F(r['second_reserve_loss_usd']) > 0}
        self.assertEqual(strongest, {'CUSIP.256677105'})
        self.assertEqual([r['second_reserve_loss_usd'] for r in effects if r['security_id'] == 'CUSIP.256677105'], ['20.48'] * 3)
        rows = [r for r in self.tables['open_end.csv'][1] if r['model'] == 'H' and r['payout'] == 'DELAY_ALL']
        self.assertEqual(next(r for r in rows if r['security_id'] == 'CUSIP.871829107')['quantity_at_ex'], '0')

    def test_fe_candidate_is_separate_and_preserves_zero_identity(self):
        summary = {(r['model'], r['policy']): r for r in self.tables['fe_transition.csv'][1]}
        rows = self.tables['calendar.csv'][1]
        self.assertEqual(len(rows), 36)
        for model, amount, remaining in (('H', '68.25', '18.05'), ('B', '0', '23.75'), ('M', '64.35', '18.05')):
            strict, trial = summary[(model, 'STRICT')], summary[(model, 'NEXT_CLOSE')]
            self.assertEqual((strict['action'], strict['open_after_count'], strict['modeled_credit_usd']), ('STOP', '6', 'UNKNOWN'))
            self.assertEqual((trial['action'], trial['open_after_count'], trial['open_after_usd'], trial['modeled_credit_usd']),
                             ('CLOSE_CONDITIONAL', '5', remaining, amount))
            self.assertEqual((trial['conditional_close'], trial['conditional_next_open'], trial['modeled_inside_session_usd']),
                             ('2020-03-02', 'NEXT_OPEN_AFTER_2020-03-02', '0'))
            self.assertEqual((trial['transition'], trial['actual_available']), ('STOP', 'UNKNOWN'))
        self.assertEqual(Counter(r['action'] for r in rows), {'PLAN_ONLY': 30, 'STOP': 3, 'CLOSE_CONDITIONAL': 3})

    def test_role_inputs_are_pinned_and_invalid_file_writes_nothing(self):
        original = Path.read_bytes
        allowed = {ROOT / path for path in self.files}
        seen = []

        def tracked(path):
            if path.is_relative_to(ROOT):
                self.assertIn(path, allowed)
                seen.append(path)
            return original(path)

        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / 'out'
            with patch.object(Path, 'read_bytes', tracked):
                run.build(ROOT, output)
            self.assertCountEqual(seen, allowed)
            for name, (fields, rows) in self.tables.items():
                with (output / name).open(encoding='utf-8', newline='') as handle:
                    reader = csv.DictReader(handle)
                    self.assertEqual(tuple(reader.fieldnames), fields)
                    self.assertEqual(list(reader), rows)
        for case, status in (('missing', 'UNKNOWN'), ('modified', 'STOP')):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as temp:
                def corrupt(path):
                    if path != ROOT / run.PRIOR:
                        return original(path)
                    if case == 'missing':
                        raise FileNotFoundError(path)
                    return original(path) + b' '

                output = Path(temp) / 'out'
                with patch.object(Path, 'read_bytes', corrupt), self.assertRaises(run.Refusal) as caught:
                    run.build(ROOT, output)
                self.assertEqual(caught.exception.status, status)
                self.assertFalse(output.exists())


if __name__ == '__main__':
    unittest.main()
