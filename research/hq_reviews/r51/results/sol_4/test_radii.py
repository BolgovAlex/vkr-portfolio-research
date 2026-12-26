"""Авторские проверки непрерывной границы и первого целого цента"""

import json
import sys
import unittest
from fractions import Fraction
from pathlib import Path


ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r51.results.sol_4.radii import analyze_radii


def calculate(base, weights, caps, prices=None):
    if prices is None:
        prices = dict.fromkeys(caps, 100)
    profile = {'kind': 'PAIR', 'left': 'B', 'right': 'M', 'base_micro': base, 'weights': weights}
    tables = analyze_radii(caps, prices, {3: {'FULL_MINUS_OLD': {'B-M': profile}}})
    row, = tables['radii.csv'][1]
    return row, {r['case']: r for r in tables['radii_witnesses.csv'][1]}


class RadiiTests(unittest.TestCase):
    def test_fractional_zero_after_saturation_and_precise_witness(self):
        a, b, c = ('A', 'BUY'), ('B', 'BUY'), ('C', 'SELL')
        weights = {a: 4, c: 2, b: -7}
        row, cases = calculate(15, weights, {a: 2, c: 5, b: 3}, {a: 100, b: 101, c: 200})
        self.assertEqual(row['continuous_loss_radius_cents'], '7/2')
        self.assertEqual(row['continuous_strict_infimum_cents'], '7/2')
        self.assertEqual(row['continuous_strict_status'], 'INFIMUM')
        self.assertEqual((row['integer_loss_cents'], row['integer_strict_cents']), (4, 4))
        self.assertEqual((row['integer_strict_previous_oriented_micro'], row['integer_strict_oriented_micro']), (1, -1))
        self.assertEqual(cases['CONTINUOUS_STRICT']['radius_cents'], '17/4')
        encoded = json.loads(cases['CONTINUOUS_STRICT']['concessions_and_prices_json'])
        self.assertEqual(encoded, [['A', 'BUY', '2/1', '102/1'], ['C', 'SELL', '17/4', '783/4']])
        effect = 15 - sum(weights[sid, side] * Fraction(value) for sid, side, value, _ in encoded)
        self.assertEqual(Fraction(cases['CONTINUOUS_STRICT']['effect_micro']), effect)
        self.assertLess(effect, 0)

    def test_integer_touch_distinguishes_first_strict_step(self):
        a = ('A', 'BUY')
        row, _ = calculate(6, {a: 2}, {a: 7})
        self.assertEqual((row['integer_loss_cents'], row['integer_strict_cents']), (3, 4))
        self.assertEqual((row['integer_loss_previous_oriented_micro'], row['integer_loss_oriented_micro']), (2, 0))
        self.assertEqual((row['integer_strict_previous_oriented_micro'], row['integer_strict_oriented_micro']), (0, -2))

    def test_exhausted_caps_attain_zero_without_allowing_reversal(self):
        a = ('A', 'SELL')
        row, cases = calculate(4, {a: 2}, {a: 2})
        self.assertEqual((row['continuous_loss_status'], row['continuous_loss_radius_cents']), ('ATTAINED', '2/1'))
        self.assertEqual((row['continuous_strict_status'], row['integer_strict_status']), ('UNREACHABLE', 'UNREACHABLE'))
        self.assertEqual(row['best_at_limits_oriented_micro'], 0)
        self.assertEqual(set(cases), {'CONTINUOUS_LOSS', 'INTEGER_LOSS'})

    def test_loss_unreachable_at_full_limits(self):
        a, b = ('A', 'BUY'), ('B', 'SELL')
        row, cases = calculate(5, {a: 2, b: 100}, {a: 2, b: 0})
        self.assertEqual(row['continuous_loss_status'], 'UNREACHABLE')
        self.assertEqual(row['integer_loss_status'], 'UNREACHABLE')
        self.assertEqual(row['best_at_limits_oriented_micro'], 1)
        self.assertFalse(cases)

    def test_negative_sign_uses_opposite_weights(self):
        a, b = ('A', 'BUY'), ('B', 'SELL')
        row, cases = calculate(-3, {a: 20, b: -2}, {a: 5, b: 4})
        self.assertEqual(row['initial_sign'], -1)
        self.assertEqual(row['continuous_loss_radius_cents'], '3/2')
        self.assertEqual(row['integer_strict_cents'], 2)
        self.assertEqual(cases['INTEGER_STRICT']['effect_micro'], '1/1')
        self.assertEqual(cases['INTEGER_STRICT']['oriented_effect_micro'], '-1/1')

    def test_initial_zero_has_no_strict_reversal_objective(self):
        a = ('A', 'BUY')
        row, cases = calculate(0, {a: 5}, {a: 2})
        self.assertEqual((row['initial_sign'], row['integer_loss_cents']), (0, 0))
        self.assertEqual(row['continuous_loss_radius_cents'], '0/1')
        self.assertEqual((row['continuous_strict_status'], row['integer_strict_status']),
                         ('NOT_APPLICABLE', 'NOT_APPLICABLE'))
        self.assertEqual(set(cases), {'CONTINUOUS_LOSS', 'INTEGER_LOSS'})
        self.assertEqual(cases['CONTINUOUS_LOSS']['concessions_and_prices_json'], '[]')


if __name__ == '__main__':
    unittest.main()
