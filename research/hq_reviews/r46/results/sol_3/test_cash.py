"""Контроль резерва, кассы, прав и повторного погашения"""

import csv
import hashlib
import io
import sys
import tempfile
import types
import unittest
from collections import Counter, defaultdict
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
run = types.ModuleType('r46_sol_3_run_test')
run.__file__ = str(HERE / 'run.py')
sys.modules[run.__name__] = run
exec(compile((HERE / 'run.py').read_bytes(), run.__file__, 'exec'), run.__dict__)

CASH_FIELDS = ('case', 'model', 'reserve_usd', 'cancel_release_usd', 'price_release_usd', 'buy_debit_usd',
               'sales_due_usd', 'fees_usd', 'cash_usd', 'rights_usd', 'scope')
FE = ('CUSIP.337932107', '2020-02-06')
FEE = D('0.0003')


def encoded(rows):
    handle = io.StringIO(newline='')
    writer = csv.DictWriter(handle, fieldnames=tuple(rows[0]), lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return handle.getvalue().encode('utf-8')


def independent_totals(files):
    packets = {(row['model'], row['security_id']): row for row in run.read_csv(files[run.PACKETS], 'packets')}
    slices = defaultdict(list)
    for row in run.read_csv(files[run.SLICES], 'slices'):
        slices[(row['case'], row['model'], row['security_id'])].append(row)
    result = defaultdict(Counter)
    for (case, model, issue), rows in slices.items():
        p = packets[(model, issue)]
        change = int(p['change'])
        executed = sum(int(r['signed_qty']) for r in rows)
        turnover = sum((D(abs(int(r['signed_qty']))) * D(r['price_cents']) / 100 for r in rows), D(0))
        fee = turnover * FEE
        totals = result[(case, model)]
        totals['fees_usd'] += fee
        if change > 0:
            limit_usd = D(p['limit_cents']) / 100
            reserve = D(p['reserve_usd'])
            paid = turnover + fee
            canceled = (change - executed) * limit_usd * (1 + FEE)
            totals['reserve_usd'] += reserve
            totals['buy_debit_usd'] += paid
            totals['cancel_release_usd'] += canceled
            totals['price_release_usd'] += reserve - paid - canceled
        else:
            totals['sales_due_usd'] += turnover - fee
    return result


class CashTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files = run.read_pinned(ROOT)
        cls.tables = run.prepare(cls.files)
        cls.independent = independent_totals(cls.files)

    def test_partial_buy_and_cancel_exact_components(self):
        p = run.Packet('H', 'TEST', 0, 10, 100, 10_003_000, False)
        f = run.order_flow(p, [(90, 4), (100, 2), (101, 0), (103, 0)])
        self.assertEqual((f.filled, f.gross, f.fee), (6, 5_600_000, 1_680))
        self.assertEqual((f.reserve, f.cancel, f.improvement, f.buy_debit), (10_003_000, 4_001_200, 400_120, 5_601_680))
        self.assertEqual(f.reserve, f.cancel + f.improvement + f.buy_debit)
        self.assertEqual(f.sales_due, 0)

    def test_partial_sell_and_zero_fill_do_not_double_charge(self):
        p = run.Packet('H', 'TEST', 7, -5, 120, 0, False)
        sale = run.order_flow(p, [(120, -3), (119, 0), (118, 0), (117, 0)])
        self.assertEqual((sale.filled, sale.fee, sale.sales_due, sale.buy_debit), (-3, 1080, 3_598_920, 0))
        buy = run.Packet('H', 'TEST', 0, 10, 100, 10_003_000, False)
        denied = run.order_flow(buy, [(101, 0), (102, 0), (104, 0), (105, 0)])
        self.assertEqual((denied.gross, denied.fee, denied.buy_debit, denied.sales_due), (0, 0, 0, 0))
        self.assertEqual((denied.cancel, denied.improvement), (buy.reserve, 0))

    def test_21_cash_rows_match_decimal_control_and_three_phases(self):
        ready = {row['model']: row for row in run.read_csv(self.files[run.READY], 'readiness')}
        availability = {(r['case'], r['model']): r for r in self.tables['availability.csv'][1]}
        cash_by_case = {(r['case'], r['model']): r for r in self.tables['cash.csv'][1]}
        self.assertEqual(self.tables['cash.csv'][0], CASH_FIELDS)
        self.assertEqual(len(cash_by_case), 21)
        self.assertEqual(len(self.tables['orders.csv'][1]), 287)
        self.assertEqual(cash_by_case.keys(), self.independent.keys())
        for (case, model), row in cash_by_case.items():
            with self.subTest(case=case, model=model):
                totals = self.independent[(case, model)]
                for field in CASH_FIELDS[2:8]:
                    self.assertEqual(D(row[field]), totals[field])
                signal = D(ready[model]['cash_usd'])
                close = signal - totals['buy_debit_usd']
                self.assertEqual(D(row['cash_usd']), close)
                self.assertEqual(D(row['rights_usd']), D(ready[model]['rights_usd']))
                timeline = availability[(case, model)]
                self.assertEqual(D(timeline['cash_signal_usd']), signal)
                self.assertEqual(D(timeline['free_after_reserve_usd']), signal - totals['reserve_usd'])
                self.assertEqual(D(timeline['free_test_close_usd']), close)
                self.assertEqual(D(timeline['cash_after_conditional_sales_settlement_usd']), close + totals['sales_due_usd'])
                self.assertEqual((timeline['actual_credit'], timeline['actual_available'], timeline['transition'],
                                  timeline['submission']), ('UNKNOWN', 'UNKNOWN', 'STOP', 'STOP'))
                self.assertEqual(row['scope'], 'SYNTHETIC_ONLY')

    def test_old_right_keys_unchanged_under_partial_fe_exit(self):
        keys = {(r['model'], r['security_id'], r['origin']): r for r in run.read_csv(self.files[run.RIGHTS], 'rights')}
        rows = self.tables['rights.csv'][1]
        self.assertEqual(len(rows), 126)
        for case in run.CASES:
            case_rows = {(r['model'], r['security_id'], r['origin']): r for r in rows if r['case'] == case}
            self.assertEqual(case_rows.keys(), keys.keys())
            for key, r in case_rows.items():
                self.assertEqual(D(r['amount_usd']), D(keys[key]['amount_usd']))
                self.assertEqual(r['planned_date'], keys[key]['planned_date'])
                self.assertEqual((r['action'], r['incremental_credit_usd']), ('PRESERVE', '0'))
        thin = {r['model']: r for r in rows if r['case'] == 'THIN' and (r['security_id'], r['origin']) == FE}
        for model, held, amount in (('H', '124', '68.25'), ('M', '114', '64.35')):
            self.assertEqual((thin[model]['sold_qty'], thin[model]['held_after'], thin[model]['amount_usd']), ('51', held, amount))
        self.assertEqual((thin['B']['packet_status'], thin['B']['held_after'], thin['B']['amount_usd']),
                         ('ABSENT_FROM_PACKET', 'UNKNOWN', '0'))

    def test_fe_copy_closes_once_including_zero_and_never_funds_intraday(self):
        _, _, original = run.reconcile_sources(self.files)
        total_keys = set(original)
        for model, credit in (('H', 68_250_000), ('B', 0), ('M', 64_350_000)):
            with self.subTest(model=model):
                after, amount = run.close_fe_once(original, model)
                self.assertEqual(amount, credit)
                self.assertEqual(after, {k: v for k, v in original.items() if k != (model, *FE)})
                with self.assertRaisesRegex(run.Refusal, 'STOP: fe:right_already_closed_or_absent'):
                    run.close_fe_once(after, model)
                self.assertEqual(set(original), total_keys)
        cash = {(r['case'], r['model']): r for r in self.tables['cash.csv'][1]}
        fe = self.tables['fe_close_test.csv'][1]
        self.assertEqual(len(fe), 21)
        self.assertEqual(Counter(r['repeat'] for r in fe), {'STOP': 21})
        for row in fe:
            primary = cash[(row['case'], row['model'])]
            self.assertEqual(row['rights_before_usd'], primary['rights_usd'])
            self.assertEqual(row['cash_test_close_before_credit_usd'], primary['cash_usd'])
            self.assertEqual(row['free_cash_delta_inside_session_usd'], '0')
            self.assertEqual(row['delta_next_open_usd'], row['credit_close_usd'])
            self.assertEqual((row['rights_before_count'], row['rights_after_count']), ('6', '5'))
            self.assertEqual(D(row['rights_before_usd']) - D(row['rights_after_usd']), D(row['credit_close_usd']))

    def test_overstatement_witnesses_attain_all_maxima(self):
        rights = {r['model']: D(r['amount_usd']) for r in run.read_csv(self.files[run.RIGHTS], 'rights')
                  if (r['security_id'], r['origin']) == FE}
        cases = {kind: {} for kind in ('SALE_PROCEEDS', 'FE_CLAIM', 'BOTH')}
        for (case, model), row in self.independent.items():
            sale = row['sales_due_usd']
            fe = rights[model]
            for kind, gap in (('SALE_PROCEEDS', sale), ('FE_CLAIM', fe), ('BOTH', sale + fe)):
                cases[kind][(case, model)] = gap
        for kind, values in cases.items():
            maximum = max(values.values())
            witnesses = [r for r in self.tables['overstatements.csv'][1] if r['error'] == kind]
            self.assertEqual({(r['case'], r['model']) for r in witnesses}, {k for k, v in values.items() if v == maximum})
            for r in witnesses:
                self.assertEqual(D(r['gap_usd']), maximum)
                self.assertEqual(D(r['wrong_cash_usd']) - D(r['correct_cash_usd']), maximum)

    def test_missing_duplicate_or_tampered_level_is_not_zero(self):
        original = run.read_csv(self.files[run.SLICES], 'slices')
        for case, rows in (
            ('missing', original[:-1]), ('duplicate', original + [original[0].copy()]),
            ('bad_price', [dict(original[0], price_cents='100000')] + original[1:]),
            ('bad_side', [dict(original[0], signed_qty='-1')] + original[1:]),
            ('overfill', [dict(original[0], signed_qty='100000')] + original[1:]),
            ('wrong_scope', [dict(original[0], scope='ACTUAL')] + original[1:]),
        ):
            with self.subTest(case=case), self.assertRaisesRegex(run.Refusal, 'STOP:'):
                run.prepare({**self.files, run.SLICES: encoded(rows)})

    def test_only_pinned_role_inputs_read_and_reordered_slices_are_equal(self):
        source = run.read_csv(self.files[run.SLICES], 'slices')
        self.assertEqual(self.tables, run.prepare({**self.files, run.SLICES: encoded(list(reversed(source)))}))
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
            self.assertEqual(run.read_pinned(ROOT), self.files)
            for name, (fields, rows) in self.tables.items():
                with (output / name).open(encoding='utf-8', newline='') as handle:
                    reader = csv.DictReader(handle)
                    self.assertEqual(tuple(reader.fieldnames), fields)
                    self.assertEqual(list(reader), rows)

    def test_missing_or_changed_files_fail_before_output(self):
        original = Path.read_bytes
        for path in self.files:
            for case, status in (('missing', 'UNKNOWN'), ('modified', 'STOP')):
                with self.subTest(path=path, case=case), tempfile.TemporaryDirectory() as temp:
                    def read_fixture(file):
                        if file != ROOT / path:
                            return original(file)
                        if case == 'missing':
                            raise FileNotFoundError(path)
                        return original(file) + b' '

                    output = Path(temp) / 'out'
                    with patch.object(Path, 'read_bytes', read_fixture), self.assertRaises(run.Refusal) as caught:
                        run.build(ROOT, output)
                    self.assertEqual(caught.exception.status, status)
                    self.assertIn(path, str(caught.exception))
                    self.assertFalse(output.exists())


if __name__ == '__main__':
    unittest.main()
