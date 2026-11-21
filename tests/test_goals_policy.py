from unittest import TestCase

import numpy as np

from tools.s09.goals_policy import replay


BASE_CONFIG = {'sessions': 8, 'initial_usd': 100., 'target_usd': 75.,
               'rebalance_sessions': 21, 'execution_delay_sessions': 1,
               'settlement_sessions': 2, 'adaptive_extra_sessions': 5,
               'fixed_reserve_usd': 0., 'commission_per_side': .001, 'price_limit': .05}


class GoalsPolicyTests(TestCase):
    def test_payment_deduction_preserves_cash_unit_price_and_offsets_wealth_loss(self):
        payments = np.zeros(9)
        payments[[3, 6]] = 15
        result = replay(np.full((9, 1), 10.), [0.], 'fixed', payments, BASE_CONFIG, trace=True)
        np.testing.assert_allclose(result['trace']['nav'], [100, 100, 100, 85, 85, 85, 70, 70, 70])
        np.testing.assert_allclose(result['trace']['unit_nav'], 1)
        self.assertAlmostEqual(result['wealth_loss'].item(), 0)
        self.assertAlmostEqual(result['shortfall'].item(), 5)
        self.assertFalse(result['any_late'].item())

    def test_refused_sale_causes_delay_and_receivable_cannot_pay_before_settlement(self):
        payments = np.zeros(9)
        payments[6] = 30
        tradable = np.ones((9, 1), dtype=bool)
        tradable[4] = False
        result = replay(np.full((9, 1), 10.), [1.], 'fixed', payments, BASE_CONFIG,
                        tradable=tradable, trace=True)
        daily = result['trace']
        self.assertAlmostEqual(daily['sale_notional'][4], 0)
        self.assertAlmostEqual(daily['sale_notional'][5], 30 / .999)
        self.assertAlmostEqual(daily['receivables'][6], 30)
        self.assertAlmostEqual(daily['paid_today'][6], 0)
        self.assertAlmostEqual(daily['settled_sales'][7], 30)
        self.assertAlmostEqual(daily['paid_today'][7], 30)
        self.assertAlmostEqual(result['max_arrears'].item(), 30)
        self.assertEqual(result['late_count'].item(), 1)
        self.assertAlmostEqual(result['wealth_loss'].item(), result['fees'].item())

    def test_dividend_uses_ex_date_units_and_does_not_fund_earlier_cash(self):
        prices = np.full((9, 1), 10.)
        prices[3:] = 9.5
        dividends = np.zeros_like(prices)
        dividends[3] = .5
        pay_days = np.full_like(prices, 6, dtype=int)
        result = replay(prices, [.8], 'fixed', np.zeros(9), BASE_CONFIG, dividends=dividends,
                        dividend_pay_day=pay_days, trace=True)
        daily = result['trace']
        self.assertEqual(daily['new_dividends'][3], 4)
        self.assertEqual(daily['settled_dividends'][3], 0)
        self.assertEqual(daily['receivables'][4], 4)
        self.assertEqual(daily['settled_dividends'][6], 4)
        np.testing.assert_allclose(daily['nav'][1:], 99.92)

    def test_future_market_changes_preserve_prefix_and_no_payment_reserves_match(self):
        marks = np.full((9, 1), 10.)
        payments = np.zeros(9)
        base = replay(marks, [.9], 'fixed', payments, BASE_CONFIG, trace=True)['trace']
        alternate = replay(marks, [.9], 'adaptive', payments, BASE_CONFIG, trace=True)['trace']
        changed = marks.copy()
        changed[5:] *= .7
        tradable = np.ones_like(marks, dtype=bool)
        tradable[5:] = False
        shocked = replay(changed, [.9], 'adaptive', payments, BASE_CONFIG,
                         tradable=tradable, trace=True)['trace']
        for name, values in base.items():
            np.testing.assert_array_equal(values, alternate[name])
            np.testing.assert_array_equal(values[:5], shocked[name][:5])
