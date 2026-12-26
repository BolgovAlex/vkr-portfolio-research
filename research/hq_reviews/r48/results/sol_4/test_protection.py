"""Авторские проверки минимаксной защиты в искусственных книгах"""

import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r48.results.sol_4.protection import analyze_protection


def subset_costs(contributions):
    costs = [(0, 0, 0)]
    for h, b, m in contributions:
        costs += [(old_h + h, old_b + b, old_m + m) for old_h, old_b, old_m in costs]
    return costs


class ProtectionTest(unittest.TestCase):
    def test_exact_minimax_cover_and_rank_gap(self):
        costs = subset_costs(((7, 0, 2), (0, 7, 2), (5, 5, 0), (0, 0, 8)))
        ranks = {'PLAN': {'ALL_FAIL': (0, 1, 2, 3), 'MAX_SHORTFALL': (2, 3, 0, 1)}}
        tables = analyze_protection(('A', 'B', 'C', 'D'), costs, {'PLAN': (5, 5, 8)}, ranks)
        fields, frontier = tables['protection.csv']
        self.assertEqual(len(frontier), 3)
        self.assertEqual(set(fields), set(frontier[0]))
        self.assertEqual([row['max_shortfall_micro'] for row in frontier], [7, 4, 0])
        self.assertEqual([row['protected_ids'] for row in frontier], ['', 'C', 'A|B'])
        self.assertEqual((frontier[2]['protected_mask'], frontier[2]['shock_mask']), (3, 12))
        self.assertEqual([frontier[2][f'{book}_balance_micro'] for book in 'hbm'], [0, 0, 0])
        self.assertEqual(frontier[2]['fully_covered'], 1)
        fields, comparison = tables['protection_shapley.csv']
        self.assertEqual(len(comparison), 10)
        self.assertEqual(set(fields), set(comparison[0]))
        gaps = {(row['ranking'], row['protected_count']): row['excess_shortfall_micro'] for row in comparison}
        self.assertEqual(gaps[('ALL_FAIL', 1)], 3)
        self.assertEqual(gaps[('ALL_FAIL', 2)], 0)
        self.assertEqual(gaps[('MAX_SHORTFALL', 1)], 0)
        self.assertEqual(gaps[('MAX_SHORTFALL', 2)], 2)
        self.assertEqual(gaps[('MAX_SHORTFALL', 3)], 2)
        self.assertEqual(gaps[('MAX_SHORTFALL', 4)], 0)

    def test_tied_witness_and_uncovered_baseline(self):
        costs = subset_costs(((1, 1, 1), (1, 1, 1)))
        ranks = {payout: {'ALL_FAIL': (1, 0), 'MAX_SHORTFALL': (0, 1)}
                 for payout in ('PLAN', 'DELAY_ALL')}
        tables = analyze_protection(('A', 'B'), costs, {'PLAN': (1, 1, 1), 'DELAY_ALL': (-1, 1, 1)}, ranks)
        _, frontier = tables['protection.csv']
        plan, = [row for row in frontier if row['payout'] == 'PLAN' and row['protected_count'] == 1]
        self.assertEqual((plan['protected_mask'], plan['minimax_ties']), (1, 2))
        delay = [row for row in frontier if row['payout'] == 'DELAY_ALL']
        self.assertEqual([row['max_shortfall_micro'] for row in delay], [3, 2, 1])
        self.assertEqual(delay[-1]['fully_covered'], 0)

    def test_missing_masks_and_invalid_rankings_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Маски'):
            analyze_protection(('A',), ((0, 0, 0),), {}, {})
        costs = subset_costs(((1, 1, 1), (1, 1, 1)))
        with self.assertRaisesRegex(ValueError, 'Шепли'):
            analyze_protection(('A', 'B'), costs, {'PLAN': (1, 1, 1)},
                               {'PLAN': {'ALL_FAIL': (0, 0), 'MAX_SHORTFALL': (0, 1)}})


if __name__ == '__main__':
    unittest.main()
