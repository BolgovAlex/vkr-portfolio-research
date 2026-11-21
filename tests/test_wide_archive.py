from collections import defaultdict
from dataclasses import replace
from unittest import TestCase

import numpy as np
import pandas as pd

from tools.long_history.wide_backtest import Event, StockLeg, simulate


class WideArchiveTests(TestCase):
    def test_locked_stock_can_be_marked_but_waits_for_trade_price(self):
        dates = pd.date_range('2019-01-02', periods=5, freq='B')
        tickers = pd.Index(['OLD', 'CHILD'])
        prices = np.array([[10., 12.], [10., 12.], [np.nan, 12.], [np.nan, 14.], [np.nan, 16.]])
        mark_only = np.zeros_like(prices, dtype=bool)
        mark_only[2:4, 1] = True
        members = np.zeros_like(prices, dtype=bool)
        members[:2, 0] = True
        terms = Event('old_to_child', 2, 0, 1, 10., 4., -1, (StockLeg('stock', 1, .5, 2, 12., 3),), False)
        market = (dates, tickers, prices, mark_only, members, {2: [terms]}, defaultdict(list))
        protocol = {'commission_per_side': .0003, 'initial_cash': 100.}

        daily, entries, _ = simulate(market, protocol, lag=1)
        self.assertEqual(daily.trades.tolist(), [0, 1, 0, 0, 1])
        self.assertAlmostEqual(daily.nav.iat[2], 100 / 1.0003)
        self.assertAlmostEqual(daily.cash.iat[2], 0)
        self.assertGreater(daily.cash.iat[3], 39)
        self.assertEqual(entries.posting.tolist(), ['cash_right', 'stock_right',
                                                    'stock_credit_after_trades', 'cash_credit_after_trades'])
        self.assertEqual(entries.date.tolist(), [dates[2], dates[2], dates[3], dates[3]])

        delayed = (*market[:5], {2: [replace(terms, cash_after_stock=True)]}, market[-1])
        _, delayed_entries, _ = simulate(delayed, protocol, lag=1)
        self.assertEqual(delayed_entries.date.tolist(), [dates[2], dates[2], dates[3], dates[4]])

    def test_second_stock_leg_converts_while_pending_and_dividend_credits_separately(self):
        dates = pd.date_range('2019-01-02', periods=7, freq='B')
        prices = np.full((7, 4), np.nan)
        prices[:2, 0] = 10
        prices[2:, 1] = 14
        prices[2, 2] = 8
        prices[3:, 3] = 16
        members = np.zeros_like(prices, dtype=bool)
        members[:2, 0] = True
        legs = (StockLeg('stock', 1, .5, 2, 14., 2),
                StockLeg('secondary_stock', 2, .25, 2, 8., 2))
        events = {2: [Event('split', 2, 0, 1, 10., 1., -1, legs, False, dividend=.2,
                            dividend_not_before=6)],
                  3: [Event('stub', 3, 2, 2, 8., 0., -1, (StockLeg('stock', 3, .5, 3, 16., 3),), False)]}
        market = (dates, pd.Index(['OLD', 'NEW', 'STUB', 'ACQUIRER']), prices,
                  np.zeros_like(members), members, events, {})
        daily, entries, _ = simulate(market, {'commission_per_side': .0003, 'initial_cash': 100.}, lag=2)
        ledger = entries.set_index(['event_id', 'posting'])
        original = 10 / 1.0003
        self.assertAlmostEqual(daily.nav.iat[2], 10.2 * original)
        self.assertAlmostEqual(daily.cash.iat[2], 0)
        self.assertAlmostEqual(ledger.at[('stub', 'prior_stock_right_converted'), 'shares'], .25 * original)
        self.assertAlmostEqual(ledger.at[('stub', 'stock_credit_after_trades'), 'shares'], .125 * original)
        self.assertNotIn(('split', 'secondary_stock_credit_after_trades'), ledger.index)
        self.assertEqual(ledger.at[('split', 'cash_credit_after_trades'), 'date'], dates[4])
        self.assertEqual(ledger.at[('split', 'dividend_credit_after_trades'), 'date'], dates[6])
        self.assertAlmostEqual(ledger.at[('split', 'dividend_credit_after_trades'), 'usd'], .2 * original)

    def test_missing_mark_does_not_liquidate_or_fund_cash(self):
        dates = pd.date_range('2019-01-02', periods=5, freq='B')
        prices = np.array([[10.], [10.], [np.nan], [np.nan], [8.]])
        members = np.array([[True], [True], [False], [False], [False]])
        market = (dates, pd.Index(['OLD']), prices, np.zeros_like(members), members, {}, {})
        protocol = {'commission_per_side': .0003, 'initial_cash': 100.}

        daily, _, missing = simulate(market, protocol, lag=2)
        self.assertEqual(daily.trades.tolist(), [0, 1, 0, 0, 1])
        self.assertAlmostEqual(daily.nav.iat[2], daily.nav.iat[1])
        self.assertAlmostEqual(daily.stress_nav.iat[2], 0.)
        self.assertAlmostEqual(daily.cash.iat[3], 0.)
        self.assertEqual(missing.stale_sessions.iat[0], 2)
        self.assertAlmostEqual(missing.end_stale_usd.iat[0], 0.)
