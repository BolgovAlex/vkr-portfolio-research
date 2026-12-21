#!/usr/bin/env python3
"""Синтетические подмены независимого восстановления R24 без рыночных данных."""
import copy
import importlib.util
from fractions import Fraction as F
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('r24_source_rebuild', Path(__file__).with_name('source_rebuild.py'))
s = importlib.util.module_from_spec(spec)
spec.loader.exec_module(s)


def fixture():
    tables = {name: [] for name in (*s.INPUT_HASHES, *s.SOURCE_HASHES)}
    prices = {'CUSIP.TOYA': F(100), 'CUSIP.TOYB': F(50)}
    limits = {'CUSIP.TOYA': F(101), 'CUSIP.TOYB': F(51)}
    rate = F(3, 10000)
    for signal, execution in s.DATES.items():
        price_file = 'r21/market/' + signal + '/closes.csv'
        for sid, price in prices.items():
            tables[price_file].append(dict(date=execution, security_id=sid, close_usd=str(price),
                                           status='conditional_nominal_vendor_close'))
        for model in s.MODELS:
            cash = F(100000)
            quantities = {'CUSIP.TOYA': 149 if model == 'H' else 2 if model == 'B' else 3,
                          'CUSIP.TOYB': 2}
            reserve = sum((quantities[x] * limits[x] * (1 + rate) for x in prices), F(0))
            gross = sum((quantities[x] * prices[x] for x in prices), F(0))
            fee = gross * rate
            spent = gross + fee
            close_cash = cash - spent
            nav = close_cash + gross
            base = dict(model=model, signal=signal, execution=execution)
            tables[s.ST].append(dict(model=model, signal=signal, nav_usd=str(cash), settled_usd=str(cash),
                                     unsettled_usd='0', rights_usd='0'))
            tables[s.CA].append(dict(**base, orders='2', cash_usd=str(cash), reserve_usd=str(reserve),
                after_reserve_usd=str(cash-reserve), spent_usd=str(spent), after_buys_usd=str(cash-spent),
                sales_pending_usd='0', payment_usd='0', close_cash_usd=str(close_cash)))
            tables[s.DAILY].append(dict(book=model, date=execution, archive_settled_usd=str(close_cash),
                archive_unsettled_usd='0', archive_rights_usd='0', archive_equity_usd=str(gross), archive_nav_usd=str(nav)))
            tables['accounts.csv'].append(dict(**base, orders='2', signal_nav_usd=str(cash), signal_cash_usd=str(cash),
                reserved_usd=str(reserve), payment_after_trades_usd='0', closing_rights_usd='0',
                archive_cash_usd=str(close_cash), archive_pending_usd='0', archive_equity_usd=str(gross),
                archive_fee_usd=str(fee), archive_nav_usd=str(nav)))
            for sid, price in prices.items():
                qty, limit = quantities[sid], limits[sid]
                key = dict(model=model, signal=signal, security_id=sid)
                trade = dict(**base, security_id=sid)
                tables[s.H].append(dict(**key, held_shares='0', mark_usd=str(price)))
                tables['positions.csv'].append(dict(**trade, held='0', close_usd=str(price), signal_mark_usd=str(price)))
                tables[s.O].append(dict(**trade, held_at_signal='0', signed_order=str(qty), signal_mark_usd=str(price), order_limit_usd=str(limit)))
                tables[s.FI].append(dict(**trade, archived_fill=str(qty), fill_price_usd=str(price)))
                tables[s.CO].append(dict(**trade, commission_usd=str(qty * price * rate)))
                tables['orders.csv'].append(dict(**trade, held='0', close_usd=str(price), side='BUY', qty=str(qty),
                    limit_usd=str(limit), archive_fee_usd=str(qty * price * rate)))
    return tables


def audit(tables):
    return s.assemble(tables, expected_orders=12, expected_positions=12,
        expected_by_date={'2020-01-02': 6, '2020-02-03': 6}, expected_pools=4)


def target(tables, name, model='H', signal='2019-12-31', sid='CUSIP.TOYA'):
    return next(row for row in tables[name] if row.get('model') == model and
                row.get('signal') == signal and row.get('security_id') == sid)


class SourceAudit(unittest.TestCase):
    def setUp(self):
        self.tables = fixture()

    def test_baseline_six_accounts_and_common_pools(self):
        result = audit(self.tables)
        self.assertEqual(result['errors'], [])
        self.assertEqual((len(result['orders']), len(result['positions']), len(result['accounts'])), (12, 12, 6))
        self.assertEqual({x['status'] for x in result['accounts']}, {'OK'})
        self.assertEqual(result['unsafe_pools'], set())
        self.assertEqual(result['unsafe_dates'], set())
        for row in result['orders']:
            self.assertEqual(row['gross_usd'], row['qty'] * row['close_usd'])
            self.assertEqual(row['fee_usd'], row['gross_usd'] * s.RATE)

    def test_control_149_is_not_substituted_by_148(self):
        target(self.tables, 'orders.csv')['qty'] = '148'
        result = audit(self.tables)
        row = next(r for r in result['orders'] if r['model'] == 'H' and r['signal'] == '2019-12-31' and r['security_id'] == 'CUSIP.TOYA')
        self.assertEqual((row['qty'], row['status']), (149, 'UNKNOWN'))
        self.assertIn(('2020-01-02', 'CUSIP.TOYA', 'BUY'), result['unsafe_pools'])
        self.assertNotIn(('2020-01-02', 'CUSIP.TOYB', 'BUY'), result['unsafe_pools'])
        self.assertEqual(result['unsafe_dates'], set())

    def test_fee_mismatch_stops_pool_not_independent_pool(self):
        target(self.tables, s.CO)['commission_usd'] = '0'
        result = audit(self.tables)
        self.assertIn(('2020-01-02', 'CUSIP.TOYA', 'BUY'), result['unsafe_pools'])
        self.assertNotIn(('2020-01-02', 'CUSIP.TOYB', 'BUY'), result['unsafe_pools'])
        self.assertEqual(result['unsafe_dates'], set())
        self.assertIn('computed fee versus archive mismatch', str(result['errors']))

    def test_wrong_execution_date_is_rejected(self):
        target(self.tables, s.FI)['execution'] = '2020-02-03'
        result = audit(self.tables)
        self.assertIn(('2020-01-02', 'CUSIP.TOYA', 'BUY'), result['unsafe_pools'])
        self.assertNotIn(('2020-01-02', 'CUSIP.TOYB', 'BUY'), result['unsafe_pools'])
        self.assertIn('execution or Close mismatch', str(result['errors']))

    def test_different_security_id_not_joined_on_lookalike(self):
        target(self.tables, s.FI)['security_id'] = 'CUSIP.TOYA_ALT'
        result = audit(self.tables)
        self.assertIn(('2020-01-02', 'CUSIP.TOYA', 'BUY'), result['unsafe_pools'])
        self.assertIn(('2020-01-02', 'CUSIP.TOYA_ALT', 'BUY'), result['unsafe_pools'])
        self.assertNotIn(('2020-01-02', 'CUSIP.TOYB', 'BUY'), result['unsafe_pools'])
        self.assertGreater(len(result['errors']), 0)

    def test_missing_one_source_row_not_zero(self):
        bad = target(self.tables, s.CO)
        self.tables[s.CO].remove(bad)
        result = audit(self.tables)
        row = next(r for r in result['orders'] if r['model'] == 'H' and r['signal'] == '2019-12-31' and r['security_id'] == 'CUSIP.TOYA')
        self.assertEqual(row['status'], 'UNKNOWN')
        self.assertIn(('2020-01-02', 'CUSIP.TOYA', 'BUY'), result['unsafe_pools'])
        self.assertNotIn(('2020-01-02', 'CUSIP.TOYB', 'BUY'), result['unsafe_pools'])
        self.assertEqual(result['unsafe_dates'], set())

    def test_unlocatable_missing_order_stops_entire_date(self):
        for table in (s.O, s.FI, s.CO, 'orders.csv'):
            self.tables[table].remove(target(self.tables, table))
        result = audit(self.tables)
        self.assertIn('2020-01-02', result['unsafe_dates'])
        self.assertNotIn('2020-02-03', result['unsafe_dates'])

    def test_oversell_keeps_initial_position_but_not_final_position_or_nav(self):
        raw = target(self.tables, s.O)
        raw['signed_order'] = '-149'
        raw['order_limit_usd'] = '99'
        target(self.tables, s.FI)['archived_fill'] = '-149'
        prepared = target(self.tables, 'orders.csv')
        prepared['side'] = 'SELL'
        prepared['limit_usd'] = '99'
        result = audit(self.tables)
        key = ('H', '2019-12-31', 'CUSIP.TOYA')
        order = next(r for r in result['orders'] if (r['model'], r['signal'], r['security_id']) == key)
        pos = next(r for r in result['positions'] if (r['model'], r['signal'], r['security_id']) == key)
        account = next(r for r in result['accounts'] if (r['model'], r['signal']) == key[:2])
        self.assertIn('oversold position', order['reason'])
        self.assertEqual(order['status'], 'UNKNOWN')
        self.assertEqual((pos['initial_status'], pos['held']), ('OK', 0))
        self.assertEqual((pos['status'], pos['closing_status']), ('UNKNOWN', 'UNKNOWN'))
        self.assertIsNone(pos['signed_order'])
        self.assertIsNone(pos['closing_shares'])
        self.assertEqual(account['status'], 'UNKNOWN')
        self.assertIsNone(account['nav_usd'])
        other = next(r for r in result['positions'] if r['model'] == 'H' and
                     r['signal'] == '2019-12-31' and r['security_id'] == 'CUSIP.TOYB')
        self.assertEqual((other['status'], other['closing_status']), ('OK', 'OK'))

    def test_missing_all_four_rows_does_not_invent_zero_order_or_nav(self):
        for table in (s.O, s.FI, s.CO, 'orders.csv'):
            self.tables[table].remove(target(self.tables, table))
        result = audit(self.tables)
        self.assertIn('2020-01-02', result['unsafe_dates'])
        for pos in result['positions']:
            if pos['execution'] == '2020-01-02':
                self.assertEqual(pos['initial_status'], 'OK')
                self.assertEqual((pos['status'], pos['closing_status']), ('UNKNOWN', 'UNKNOWN'))
                self.assertIsNone(pos['signed_order'])
                self.assertIsNone(pos['closing_shares'])
            else:
                self.assertEqual(pos['closing_status'], 'OK')
        for account in result['accounts']:
            if account['execution'] == '2020-01-02':
                self.assertEqual(account['status'], 'UNKNOWN')
                self.assertIsNone(account['nav_usd'])
            else:
                self.assertEqual(account['status'], 'OK')

    def test_wrong_book_order_count_is_detected_before_positions_and_nav(self):
        funds = next(r for r in self.tables[s.CA] if r['model'] == 'M' and r['signal'] == '2019-12-31')
        funds['orders'] = '99'
        result = audit(self.tables)
        self.assertIn('2020-01-02', result['unsafe_dates'])
        for pos in result['positions']:
            if pos['execution'] == '2020-01-02':
                self.assertEqual(pos['initial_status'], 'OK')
                self.assertEqual(pos['closing_status'], 'UNKNOWN')
                self.assertIsNone(pos['closing_shares'])
        for account in result['accounts']:
            if account['execution'] == '2020-01-02':
                self.assertEqual(account['status'], 'UNKNOWN')
                self.assertIsNone(account['nav_usd'])

    def test_cash_chain_mismatch_marks_account(self):
        row = next(r for r in self.tables[s.CA] if r['model'] == 'H' and r['signal'] == '2019-12-31')
        row['after_buys_usd'] = '0'
        result = audit(self.tables)
        acc = next(r for r in result['accounts'] if r['model'] == 'H' and r['signal'] == '2019-12-31')
        self.assertEqual(acc['status'], 'UNKNOWN')
        self.assertIn('cash timing or amounts', acc['reason'])

    def test_duplicate_order_is_not_silently_overwritten(self):
        self.tables[s.O].append(copy.deepcopy(target(self.tables, s.O)))
        result = audit(self.tables)
        self.assertIn(('2020-01-02', 'CUSIP.TOYA', 'BUY'), result['unsafe_pools'])
        self.assertIn('duplicate', str(result['errors']))


if __name__ == '__main__':
    unittest.main(verbosity=2)
