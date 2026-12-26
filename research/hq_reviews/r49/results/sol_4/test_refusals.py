"""Проверки стоимости отказа на искусственных заявках"""

import copy
import sys
import unittest
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r49.results.sol_4.refusals import SCOPE, analyze_refusals


def example(order, limit, marks, *, held=0, events=None, mandatory=False, reason='LIMIT_PRICE'):
    seed = {'books': {'H': {'positions': {
        'X': {'change': order, 'limit_cents': limit, 'held': held, 'exit': mandatory},
    }}}}
    events = {} if events is None else events
    frames = []
    for t, mark in enumerate(marks):
        ex = {'X': {'origin': f'D{t}', 'rate': events[t][0], 'due': events[t][1]}} if t in events else {}
        frames.append({'day': {'scope': SCOPE, 'case': 'CASE', 't': t, 'marks': {'X': mark}, 'ex': ex}, 'deals': {
            'H': {'fills': {'X': 0} if t == 0 else {}, 'reasons': {'X': reason} if t == 0 else {}},
        }})
    return seed, {'CASE': frames}


def result(*args, **kwargs):
    seed, frames = example(*args, **kwargs)
    tables = analyze_refusals(seed, frames)
    row, = tables['refusals.csv'][1]
    by_side = {entry['side']: entry for entry in tables['refusal_summary.csv'][1]}
    return row, by_side[row['side']]


class RefusalTests(unittest.TestCase):
    def test_buy_sign_reversal_ex_at_trade_day_excluded(self):
        row, summary = result(10, 100, [112, 105, 90, 95, 94],
                              events={0: (250_000, 2), 1: (20_000, 3), 2: (10_000, None), 3: (5_000, None)})
        self.assertEqual(row['price_shift_to_limit_cents'], -12)
        self.assertEqual([row[key] for key in ('d0_move_micro', 'd0_fee_micro', 'd0_rights_micro', 'd0_refusal_micro')],
                         [600_000, 3_000, -350_000, 253_000])
        self.assertEqual((row['first_touch_t'], row['first_touch_cents']), (2, 90))
        self.assertEqual([row[key] for key in ('late_move_micro', 'late_fee_micro', 'late_rights_micro', 'late_refusal_micro')],
                         [-400_000, 2_700, -50_000, -447_300])
        self.assertEqual((row['d0_outcome'], row['late_outcome'], row['late_changes_outcome']), ('BENEFICIAL', 'HARMFUL', 1))
        self.assertEqual((summary['beneficial_refusals'], summary['late_changed_outcomes']), (1, 1))

    def test_sell_retained_right_and_loss_on_mandatory_exit(self):
        row, summary = result(-4, 1000, [980, 1010, 990, 970, 980], held=4, mandatory=True,
                              events={0: (100_000, 2), 1: (50_000, 3), 3: (100_000, None)})
        self.assertEqual((row['price_shift_to_limit_cents'], row['required_exit']), (20, 1))
        self.assertEqual([row[key] for key in ('d0_move_micro', 'd0_fee_micro', 'd0_rights_micro', 'd0_refusal_micro')],
                         [-800_000, 12_000, 600_000, -188_000])
        self.assertEqual([row[key] for key in ('late_move_micro', 'late_fee_micro', 'late_rights_micro', 'late_refusal_micro')],
                         [-1_200_000, 12_120, 400_000, -787_880])
        self.assertEqual((summary['required_exits_refused'], summary['required_exits_harmed']), (1, 1))

    def test_neutral_is_priced_and_late_limit_tie_is_a_touch(self):
        row, summary = result(1, 1000, [1001, 1001, 1001, 1001, 1000], events={1: (3000, None)})
        self.assertEqual((row['d0_refusal_micro'], row['d0_outcome'], row['first_touch_t']), (0, 'NEUTRAL', 4))
        self.assertEqual((row['late_refusal_micro'], row['late_changes_outcome']), (3000, 1))
        self.assertEqual((summary['priced_refusals'], summary['neutral_refusals']), (1, 1))

    def test_holding_failure_keeps_price_touch_without_impossible_counterfactual(self):
        row, summary = result(-2, 100, [100, 95, 104, 100, 90], held=1, reason='INSUFFICIENT_HOLDING')
        self.assertEqual((row['price_shift_to_limit_cents'], row['first_touch_t']), (0, 2))
        self.assertEqual((row['valuation_status'], row['auction_access']), ('NOT_APPLICABLE', 'UNKNOWN'))
        self.assertIsNone(row['d0_refusal_micro'])
        self.assertIsNone(row['late_refusal_micro'])
        self.assertEqual((summary['refusals'], summary['priced_refusals'], summary['priced_touches']), (1, 0, 0))

    def test_no_touch_and_inputs_are_unchanged(self):
        seed, frames = example(2, 100, [105, 103, 107, 101, 102])
        before = copy.deepcopy((seed, frames))
        tables = analyze_refusals(seed, frames)
        row, = tables['refusals.csv'][1]
        self.assertEqual((seed, frames), before)
        self.assertEqual(set(row), set(tables['refusals.csv'][0]))
        self.assertIsNone(row['first_touch_t'])
        self.assertIsNone(row['late_changes_outcome'])


if __name__ == '__main__':
    unittest.main()
