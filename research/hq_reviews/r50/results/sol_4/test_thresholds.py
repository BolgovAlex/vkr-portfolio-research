"""Проверки порогов и нормировки надбавки на начало периода"""

import sys
import unittest
from fractions import Fraction
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r50.results.sol_4.thresholds import _axis_boundary, analyze_thresholds


def _test_panel(b_levels, h_levels, m_levels):
    return {
        model: {step: {'nav_micro': value} for step, value in zip((0, 21, 40), levels, strict=True)}
        for model, levels in (('B', b_levels), ('H', h_levels), ('M', m_levels))
    }


def _order(model, step, turnover, signed_qty):
    return {'model': model, 'step': step, 'execution_notional_micro': turnover, 'signed_qty': signed_qty}


class ThresholdTests(unittest.TestCase):
    def test_increasing_and_decreasing_gap(self):
        left, right = Fraction(9, 10), Fraction(1)
        result = _axis_boundary(left, right, Fraction(1, 50), Fraction(1, 25))
        self.assertEqual((result['threshold_status'], result['threshold']), ('ATTAINED', '5/1'))
        self.assertEqual((result['sign_at_zero'], result['sign_below_threshold'], result['sign_above_threshold']), (-1, -1, 1))
        reversed_pair = _axis_boundary(right, left, Fraction(1, 25), Fraction(1, 50))
        self.assertEqual((reversed_pair['threshold_status'], reversed_pair['threshold']), ('ATTAINED', '5/1'))
        self.assertEqual((reversed_pair['sign_below_threshold'], reversed_pair['sign_above_threshold']), (1, -1))

    def test_unreachable_and_entire_axis(self):
        self.assertEqual(_axis_boundary(Fraction(2), Fraction(1), Fraction(0), Fraction(1))['threshold_status'], 'UNREACHABLE')
        self.assertEqual(_axis_boundary(Fraction(2), Fraction(1), Fraction(1), Fraction(1))['threshold_status'], 'UNREACHABLE')
        self.assertEqual(_axis_boundary(Fraction(2), Fraction(2), Fraction(1), Fraction(1))['threshold_status'], 'EQUALITY_ALL')
        at_zero = _axis_boundary(Fraction(2), Fraction(2), Fraction(1), Fraction(0))
        self.assertEqual((at_zero['threshold'], at_zero['sign_below_threshold'], at_zero['sign_above_threshold']), ('0/1', '', -1))

    def test_algebraic_equality_requires_positive_nav_for_interpretation(self):
        result = _axis_boundary(Fraction(2), Fraction(1), Fraction(1, 2), Fraction(3, 10))
        self.assertEqual((result['threshold_status'], result['threshold']), ('NONPOSITIVE_NAV', '5/1'))

    def test_period_endpoints_and_noncommon_start_nav(self):
        panel = _test_panel((100_000, 200_000, 218_000), (100_000, 100_000, 109_000), (100_000, 100_000, 109_000))
        orders = [
            _order('B', 0, 999_999, 13),
            _order('B', 1, 90_000, 2), _order('B', 21, 110_000, 3), _order('H', 21, 1_000, 10),
            _order('B', 22, 50_000, -2), _order('B', 40, 150_000, 2),
            _order('H', 22, 40_000, 1), _order('H', 40, 60_000, -1),
        ]
        tables = analyze_thresholds(panel, orders)
        by_period = {row['period']: row for row in tables['joint_regions.csv'][1] if row['pair'] == 'B-H'}
        self.assertEqual(by_period['JAN']['turnover_gap_per_bp'], '199/1000000')
        self.assertEqual(by_period['JAN']['share_gap_per_cent'], '-1/2')
        self.assertEqual(by_period['WHOLE']['turnover_gap_per_bp'], '299/1000000')
        self.assertEqual(by_period['FEB']['turnover_gap_per_bp'], '0/1')
        self.assertEqual(by_period['FEB']['share_gap_per_cent'], '0/1')
        feb = [row for row in tables['thresholds.csv'][1] if row['period'] == 'FEB' and row['pair'] == 'B-H']
        self.assertEqual([row['threshold_status'] for row in feb], ['EQUALITY_ALL', 'EQUALITY_ALL'])

    def test_joint_slice_boundary_uses_both_charges(self):
        panel = _test_panel((100_000, 200_000, 210_000), (100_000, 100_000, 109_000), (100_000, 100_000, 109_000))
        orders = [_order('B', 22, 200_000, -2), _order('H', 40, 50_000, 2)]
        tables = analyze_thresholds(panel, orders)
        group = [row for row in tables['joint_slices.csv'][1] if row['period'] == 'FEB' and row['pair'] == 'B-H']
        self.assertEqual([row['turnover_fee_bp'] for row in group], [0, 1, 10, 50])
        last = group[-1]
        self.assertEqual(last['return_gap_at_zero_share_fee'], '-17/400')
        self.assertEqual(last['return_gap_at_zero_share_fee_pp'], '-4.250000')
        self.assertEqual((last['threshold'], last['sign_above_threshold']), ('17/40', 1))
        self.assertEqual(last['both_nav_positive_at_zero_share_fee'], 1)
        region = next(row for row in tables['joint_regions.csv'][1] if row['period'] == 'FEB' and row['pair'] == 'B-H')
        gap = (Fraction(region['initial_return_gap']) - 50 * Fraction(region['turnover_gap_per_bp'])
               - Fraction(last['threshold']) * Fraction(region['share_gap_per_cent']))
        self.assertEqual(gap, 0)


if __name__ == '__main__':
    unittest.main()
