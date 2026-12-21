#!/usr/bin/env python3
"""Искусственные проверки локализации UNKNOWN и сводки общих рядов R24."""
import importlib.util
from fractions import Fraction as F
from pathlib import Path
import unittest

MODULE_PATH = Path(__file__).with_name('run.py')
spec = importlib.util.spec_from_file_location('r24_terra_a_pools', MODULE_PATH)
if spec is None or spec.loader is None:
    raise RuntimeError('Не найден загрузчик run.py')
run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run)


def order(security_id, model, qty, *, execution='2020-01-02', side='BUY',
          close=F(100), limit=F(101), status='OK'):
    return dict(execution=execution, security_id=security_id, side=side,
                model=model, qty=qty, close_usd=close, limit_usd=limit, status=status)


def by_security(pools):
    return {p['security_id']: p for p in pools}


def five_sell_pools():
    rows = []
    for threshold in (0, 10, 50, 100, 150):
        security_id = 'SYN_' + str(threshold).zfill(3)
        limit = F(100) - F(threshold, 100)
        for model, qty in (('H', 9), ('B', 1), ('M', 1)):
            rows.append(order(security_id, model, qty, side='SELL', close=F(100), limit=limit))
    return rows


class UnknownIsolation(unittest.TestCase):
    def setUp(self):
        self.good_same_date = order('GOOD_SAME', 'H', 4)
        self.good_next_date = order('GOOD_NEXT', 'M', 5, execution='2020-02-03')

    def assert_isolated(self, bad_rows, reason, expected_h, expected_b):
        all_orders = bad_rows + [self.good_same_date, self.good_next_date]
        pools, diagnostics = run.make_pools(all_orders, set(), set())
        found = by_security(pools)
        self.assertEqual(len(found), 3)
        bad = found['BAD']
        self.assertEqual(bad['status'], 'UNKNOWN')
        self.assertIn(reason, bad['reason'])
        self.assertEqual((bad['q_H'], bad['q_B'], bad['q_M']), (expected_h, expected_b, 'UNKNOWN'))
        self.assertEqual((bad['N'], bad['C'], bad['L'], bad['positive_sizes']), ('', '', '', ''))
        self.assertTrue(any(x['scope'] == 'pool' and x['key'][1] == 'BAD' and reason in x['reason']
                            for x in diagnostics))
        self.assertEqual(found['GOOD_SAME']['status'], 'OK')
        self.assertEqual((found['GOOD_SAME']['q_H'], found['GOOD_SAME']['q_B'],
                          found['GOOD_SAME']['q_M']), (4, 0, 0))
        self.assertEqual(found['GOOD_NEXT']['status'], 'OK')
        self.assertEqual((found['GOOD_NEXT']['q_H'], found['GOOD_NEXT']['q_B'],
                          found['GOOD_NEXT']['q_M']), (0, 0, 5))
        controls = run.make_controls(all_orders, pools)
        self.assertEqual(len(controls), 20)
        self.assertEqual({row['security_id'] for row in controls}, {'GOOD_SAME', 'GOOD_NEXT'})
        summary = {row['execution']: row for row in run.summarize(all_orders, pools, controls)}
        self.assertEqual(summary['ALL']['unknown_pools'], 1)
        self.assertEqual(summary['ALL']['known_pools'], 2)
        self.assertEqual(summary['ALL']['orders_known'], 2)

    def test_missing_close_is_unknown_not_zero(self):
        self.assert_isolated([order('BAD', 'H', 9, close=None), order('BAD', 'B', 1)],
                             'INVALID_PRICE_OR_LIMIT', 'UNKNOWN', 1)

    def test_missing_quantity_is_unknown_not_zero(self):
        self.assert_isolated([order('BAD', 'H', None), order('BAD', 'B', 1)],
                             'INVALID_QUANTITY', 'UNKNOWN', 1)

    def test_conflicting_model_duplicate_is_unknown_not_zero(self):
        self.assert_isolated([order('BAD', 'H', 9), order('BAD', 'H', 7), order('BAD', 'B', 1)],
                             'DUPLICATE_OR_UNKNOWN_MODEL', 'UNKNOWN', 1)

    def test_mismatch_in_close_or_limit_is_unknown_not_zero(self):
        for altered in (order('BAD', 'B', 1, close=F(99)),
                        order('BAD', 'B', 1, limit=F(102))):
            with self.subTest(altered=altered):
                self.assert_isolated([order('BAD', 'H', 9), altered],
                                     'PRICE_OR_LIMIT_MISMATCH', 9, 1)

    def test_explicit_unsafe_key_only_blocks_its_pool(self):
        orders = [order('BAD', 'H', 9), order('BAD', 'B', 1),
                  self.good_same_date, self.good_next_date]
        unsafe = {('2020-01-02', 'BAD', 'BUY')}
        pools, diagnostics = run.make_pools(orders, unsafe, set())
        found = by_security(pools)
        self.assertEqual(found['BAD']['status'], 'UNKNOWN')
        self.assertIn('SOURCE_INCONSISTENT', found['BAD']['reason'])
        self.assertEqual((found['BAD']['q_H'], found['BAD']['q_B'], found['BAD']['q_M']),
                         (9, 1, 'UNKNOWN'))
        self.assertEqual(found['GOOD_SAME']['status'], 'OK')
        self.assertEqual(found['GOOD_NEXT']['status'], 'OK')
        controls = run.make_controls(orders, pools)
        self.assertEqual({c['security_id'] for c in controls}, {'GOOD_SAME', 'GOOD_NEXT'})
        self.assertTrue(diagnostics)

    def test_unsafe_date_does_not_propagate_to_other_date(self):
        orders = [order('BAD', 'H', 9), self.good_same_date, self.good_next_date]
        pools, _ = run.make_pools(orders, set(), {'2020-01-02'})
        found = by_security(pools)
        for security_id in ('BAD', 'GOOD_SAME'):
            self.assertEqual(found[security_id]['status'], 'UNKNOWN')
            self.assertIn('DATE_INCOMPLETE', found[security_id]['reason'])
        self.assertEqual(found['GOOD_NEXT']['status'], 'OK')
        controls = run.make_controls(orders, pools)
        self.assertEqual(len(controls), 10)
        self.assertEqual({c['security_id'] for c in controls}, {'GOOD_NEXT'})


class SharedSellLiquidity(unittest.TestCase):
    def setUp(self):
        self.orders = five_sell_pools()
        self.pools, self.diagnostics = run.make_pools(self.orders, set(), set())
        self.controls = run.make_controls(self.orders, self.pools)

    def test_five_thresholds_and_distinct_sizes(self):
        self.assertEqual(self.diagnostics, [])
        self.assertEqual(len(self.pools), 5)
        self.assertEqual(len(self.controls), 150)
        for pool in self.pools:
            threshold = int(pool['security_id'].split('_')[1])
            self.assertEqual(pool['status'], 'OK')
            self.assertEqual((pool['q_H'], pool['q_B'], pool['q_M'], pool['N']), (9, 1, 1, 9))
            self.assertEqual(pool['positive_sizes'], '1;9')
            self.assertEqual(pool['limit_radius_bp'], F(threshold))

    def test_width_and_walk_counts_have_different_denominators(self):
        summaries = {x['execution']: x for x in run.summarize(self.orders, self.pools, self.controls)}
        for execution in ('2020-01-02', 'ALL'):
            with self.subTest(execution=execution):
                row = summaries[execution]
                self.assertEqual((row['known_pools'], row['unknown_pools'], row['orders_known']), (5, 0, 15))
                self.assertEqual(row['pools_multiple_positive_sizes'], 5)
                self.assertEqual((row['pools_width_changes'], row['pools_limit_reached_10_to_100'],
                                  row['pools_limit_at_10'], row['pools_limit_at_100']), (3, 2, 1, 1))
                self.assertEqual((row['orders_width_changes'], row['orders_limit_reached_10_to_100'],
                                  row['orders_limit_at_10'], row['orders_limit_at_100']), (9, 6, 3, 3))
                self.assertEqual((row['orders_walk_changes_full'], row['orders_walk_changes_free']), (3, 3))
        self.assertEqual(summaries['2020-02-03']['known_pools'], 0)

    def test_each_book_uses_one_common_literal_prefix(self):
        by_key = {(c['security_id'], c['model'], c['radius'], c['mode']): c for c in self.controls}
        for threshold in (0, 10, 50, 100, 150):
            security_id = 'SYN_' + str(threshold).zfill(3)
            limit_width = F(threshold, 100)
            for radius in ('0', '1', '10', '100', 'LIMIT'):
                width = limit_width if radius == 'LIMIT' else min(limit_width, F(int(radius), 100))
                for mode, capacity in (('FULL_CAP', 9), ('FREE_CAP', 4)):
                    ladder = [F(100)] * (capacity // 2) + [F(100) - width] * (capacity - capacity // 2)
                    run.validate_ladder(ladder, F(100), F(100) - limit_width, 'SELL')
                    for model, qty in (('H', 9), ('B', 1), ('M', 1)):
                        c = by_key[(security_id, model, radius, mode)]
                        observed = ladder[:min(qty, capacity)]
                        gross = sum(observed, F(0))
                        walk = sum((F(100) - price for price in observed), F(0))
                        self.assertEqual((c['capacity'], c['filled'], c['walk_usd'], c['gross_usd'], c['fee_usd']),
                                         (capacity, len(observed), walk, gross, gross * F(3, 10000)))
                    self.assertEqual(ladder[:1], [F(100)])
                    b = by_key[(security_id, 'B', radius, mode)]
                    m = by_key[(security_id, 'M', radius, mode)]
                    self.assertEqual((b['walk_usd'], b['gross_usd'], b['fee_usd']),
                                     (m['walk_usd'], m['gross_usd'], m['fee_usd']))

    def test_unknown_pool_excluded_from_known_denominators(self):
        orders = self.orders + [order('MISSING', 'H', None)]
        pools, diagnostics = run.make_pools(orders, set(), set())
        controls = run.make_controls(orders, pools)
        result = {x['execution']: x for x in run.summarize(orders, pools, controls)}['ALL']
        self.assertEqual((result['pool_rows'], result['known_pools'], result['unknown_pools']), (6, 5, 1))
        self.assertEqual(result['orders_known'], 15)
        self.assertEqual((result['pools_width_changes'], result['orders_width_changes']), (3, 9))
        self.assertEqual((result['orders_walk_changes_full'], result['orders_walk_changes_free']), (3, 3))
        self.assertEqual(len(controls), 150)
        self.assertEqual(by_security(pools)['MISSING']['q_H'], 'UNKNOWN')
        self.assertTrue(diagnostics)


if __name__ == '__main__':
    unittest.main(verbosity=2)
