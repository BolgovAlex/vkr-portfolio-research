from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace
import unittest

import numpy as np
import pandas as pd

from tools.s09 import m05_policy_year as annual


class AnnualPathTests(unittest.TestCase):
    def setUp(self):
        self.dates = tuple(date(2020, 1, 2) + timedelta(days=day) for day in range(7))
        self.source = SimpleNamespace(
            names=('A', 'B'), origin_levels=np.array([200., 50.]),
            prices=np.array([[100., 50.], [90., 55.], [92., 55.]]),
            history=np.array([[192., 45.], [200., 50.]]),
            events=(SimpleNamespace(ex_index=1, key='A', amount='10', pay_lag=2, evidence='fixture'),),
        )

    def test_block_scales_cash_and_preserves_nominal_price_and_payment_lag(self):
        path = annual.draw_scenario(self.source, [0], 2, self.dates)
        np.testing.assert_allclose(path.prices, [[200., 50.], [180., 55.], [184., 55.]])
        event = path.events[self.dates[1]]['A']
        self.assertEqual(event.cash_usd, Decimal('20'))
        self.assertEqual(event.payable_on, pd.Timestamp(self.dates[3]))
        result = annual.policy_levels(self.source, path, self.dates[:3])
        np.testing.assert_allclose(result[2], [200., 55.])
        np.testing.assert_allclose(result[3], [200. * 184 / 180, 55.])

    def test_future_price_changes_only_realized_policy_history_after_its_date(self):
        path = annual.draw_scenario(self.source, [0, 0], 2, self.dates)
        before = annual.policy_levels(self.source, path, self.dates[:5])
        changed = path.prices.copy()
        changed[2, 0] *= 1.20
        after = annual.policy_levels(self.source, replace(path, prices=changed), self.dates[:5])
        np.testing.assert_array_equal(before[:3], after[:3])
        self.assertNotEqual(before[3, 0], after[3, 0])


if __name__ == '__main__':
    unittest.main()
