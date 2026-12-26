"""Авторские проверки Шепли с прямым подсчетом перестановок"""

import sys
import unittest
from fractions import Fraction
from itertools import permutations
from math import factorial
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r48.results.sol_4.shapley import analyze_shapley


class ShapleyTests(unittest.TestCase):
    def setUp(self):
        self.ids = ('A', 'B', 'C')
        steps = ((2_000_000, 2_000_000, 0), (1_000_000, 0, 2_000_000), (0, 1_000_000, 1_000_000))
        self.costs = [tuple(sum(step[book] for issue, step in enumerate(steps) if mask & (1 << issue))
                            for book in range(3))
                      for mask in range(8)]
        self.room = {'PLAN': (2_000_000, 1_000_000, 1_000_000), 'DELAY_ALL': (1_000_000, 0, 0)}
        self.tables, self.rankings = analyze_shapley(self.ids, self.costs, self.room)
        self.rows = {(row['payout'], row['condition'], row['security_id']): row
                     for row in self.tables['shapley.csv'][1]}

    def test_strict_deficit_and_pivot_counts(self):
        keys = [('PLAN', 'H', security) for security in self.ids]
        self.assertEqual([self.rows[key]['indicator_shapley'] for key in keys], ['1/2', '1/2', '0/1'])
        self.assertEqual([self.rows[key]['indicator_pivots_by_size'] for key in keys],
                         ['0|1|1', '0|1|1', '0|0|0'])
        self.assertEqual([row['coalitions_per_issue'] for row in self.tables['shapley_sizes.csv'][1]], [1, 2, 1])
        self.assertEqual(self.rankings['PLAN']['ALL_FAIL'], (0, 1, 2))

    def test_all_games_match_permutation_average(self):
        # Прямой расчет по порядкам добавления для трех выпусков
        for payout, room in self.room.items():
            direct = {}
            issue_count = len(self.ids)
            order_count = factorial(issue_count)
            for order in permutations(range(issue_count)):
                mask = 0
                for bit in order:
                    after = mask | 1 << bit
                    previous = [max(0, cost - available) for cost, available in zip(self.costs[mask], room)]
                    following = [max(0, cost - available) for cost, available in zip(self.costs[after], room)]
                    changes = {model: (int(y > 0) - int(x > 0), y - x)
                               for model, x, y in zip(('H', 'B', 'M'), previous, following)}
                    changes['ALL_FAIL'] = (int(all(following)) - int(all(previous)), 0)
                    changes['MAX_SHORTFALL'] = (0, max(following) - max(previous))
                    for condition, (indicator, amount) in changes.items():
                        key = (payout, condition, self.ids[bit])
                        total_indicator, total_amount = direct.get(key, (0, 0))
                        direct[key] = (total_indicator + indicator, total_amount + amount)
                    mask = after
            for key, (indicator, amount) in direct.items():
                with self.subTest(key=key):
                    row = self.rows[key]
                    if row['indicator_shapley']:
                        self.assertEqual(Fraction(row['indicator_shapley']), Fraction(indicator, order_count))
                    if row['shortfall_shapley_usd']:
                        self.assertEqual(Fraction(row['shortfall_shapley_usd']), Fraction(amount, order_count * 1_000_000))

    def test_ties_and_rank_changes(self):
        self.assertEqual(self.rankings['PLAN']['MAX_SHORTFALL'], (0, 1, 2))
        changes = {(row['condition'], row['security_id']): row for row in self.tables['shapley_rank_changes.csv'][1]}
        for condition, sid in changes:
            row = changes[condition, sid]
            if row['plan_indicator_rank'] != '':
                self.assertEqual(row['indicator_rank_change'],
                                 self.rows['DELAY_ALL', condition, sid]['indicator_rank']
                                 - self.rows['PLAN', condition, sid]['indicator_rank'])
            if row['plan_shortfall_rank'] != '':
                self.assertEqual(row['shortfall_rank_change'],
                                 self.rows['DELAY_ALL', condition, sid]['shortfall_rank']
                                 - self.rows['PLAN', condition, sid]['shortfall_rank'])

        _, rankings = analyze_shapley(('B', 'A'), [(0, 0, 0)] * 4, self.room)
        self.assertEqual(rankings['PLAN']['ALL_FAIL'], (1, 0))

    def test_invalid_coalition_coverage(self):
        with self.assertRaisesRegex(ValueError, 'покрытие масок'):
            analyze_shapley(self.ids, self.costs[:-1], self.room)


if __name__ == '__main__':
    unittest.main()
