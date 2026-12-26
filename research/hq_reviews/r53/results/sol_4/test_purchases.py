"""Авторские проверки права на закрытии, медианы и ценового порога"""

import sys
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r53.results.sol_4.inputs import ASSETS, FORECAST, KIT, PORTFOLIO, Sources, read_inputs
from research.hq_reviews.r53.results.sol_4.purchases import book_summary, measure_purchase, threshold, threshold_rows


def purchase(ex):
    return {'model': 'H', 'security_id': 'X', 'symbol': 'X', 'index0': 0, 'shares': 2, 'mark_cents': 100,
            'entry_cents': 90, 'jan_cents': 105, 'end_cents': 110, 'limit_cents': 101,
            'fee_micro': 540, 'ex': ex, 'amount_micro': 450_000}


def median():
    return {'HIST': Fraction(1, 10), 'ML': Fraction(-1, 200)}


class PurchaseTests(unittest.TestCase):
    def test_move_before_purchase_is_separate_from_interval_return(self):
        row = measure_purchase(purchase('2020-01-02'), median())
        self.assertEqual(row['entry_move_micro'], -200_000)
        self.assertEqual(row['entry_shortfall_micro'], -199_460)
        self.assertEqual(row['held_right_micro'], 0)
        self.assertEqual(row['observed_net_micro'], 399_460)
        self.assertEqual(row['hist_net_micro'], 179_460)
        self.assertEqual(row['actual_minus_hist_micro'], 220_000)

    def test_right_on_end_closing_is_included_once(self):
        row = measure_purchase(purchase('2020-02-03'), median())
        self.assertEqual((row['held_right_micro'], row['last_right_micro']), (900_000, 900_000))
        self.assertEqual(row['last_transition_micro'], 1_000_000)
        self.assertEqual(row['observed_net_micro'] - row['jan_net_micro'], row['last_transition_micro'])

    def test_limit_can_include_touch_without_a_strict_loss(self):
        row = threshold(20_006, 10_003, 2)
        self.assertEqual(row['status'], 'TOUCH')
        self.assertEqual(row['first_nonpositive_cent'], 2)
        self.assertEqual(row['net_at_first_micro'], 0)
        self.assertEqual(row['first_strict_negative_cent'], '')

    def test_fractional_zero_and_missing_positive_start(self):
        row = threshold(Fraction(20_005, 2), 10_003, 1)
        self.assertEqual(row['status'], 'NEGATIVE')
        self.assertEqual(row['first_strict_negative_cent'], 1)
        self.assertEqual(row['net_at_first_micro'], Fraction(-1, 2))
        self.assertEqual(threshold(0, 10_003, 2)['status'], 'NO_INITIAL_PROFIT')
        self.assertEqual(threshold(20_007, 10_003, 2)['status'], 'NOT_REACHED')

    def test_only_admitted_prices_and_the_one_forecast_file_are_read(self):
        pinned = Sources.pinned
        opened = []

        def trace(sources, path):
            opened.append(path)
            return pinned(sources, path)

        with patch.object(Sources, 'pinned', trace):
            assets, purchases, forecasts = read_inputs(Sources(ROOT))
        self.assertEqual(opened, [KIT, ASSETS, PORTFOLIO, FORECAST])
        self.assertEqual((len(assets), len(purchases), len(forecasts)), (16, 30, 16))
        model = [measure_purchase(row, forecasts[row['security_id']]) for row in purchases]
        self.assertEqual(len(threshold_rows(model)), 90)
        for book in book_summary(model):
            self.assertEqual(book['observed_net_micro'], book['jan_net_micro'] + book['last_transition_micro'])


if __name__ == '__main__':
    unittest.main()
