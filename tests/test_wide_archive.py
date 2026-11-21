from collections import defaultdict
from dataclasses import replace
from unittest import TestCase

import numpy as np
import pandas as pd

from tools.long_history.wide_backtest import Event, simulate


class WideArchiveTests(TestCase):
    def test_locked_stock_can_be_marked_but_waits_for_trade_price(self):
        dates = pd.date_range('2019-01-02', periods=5, freq='B')
        tickers = pd.Index(['OLD', 'CHILD'])
        prices = np.array([[10., 12.], [10., 12.], [np.nan, 12.], [np.nan, 14.], [np.nan, 16.]])
        mark_only = np.zeros_like(prices, dtype=bool)
        mark_only[2:4, 1] = True
        members = np.zeros_like(prices, dtype=bool)
        members[:2, 0] = True
        terms = Event('old_to_child', 2, 0, 1, 10., 4., 1, .5, 2, 12., 3, -1, False)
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
