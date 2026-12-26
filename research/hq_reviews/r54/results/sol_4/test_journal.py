"""Проверки различий исполнения и оценки на искусственной ленте"""

import copy
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r54.results.sol_4.journal import analyze_journal


def packet(sid, held, change=0, limit_cents=None):
    return {'model': 'H', 'security_id': sid, 'held': held, 'change': change, 'limit_cents': limit_cents,
            'required_exit': change < 0 and held + change == 0}


def sample():
    packets = [packet('A', 1, 2, 100), packet('B', 3, -3, 100), packet('C', 4), packet('E', 0)]
    prices = {0: {'A': 100, 'B': 100, 'C': 500, 'D': 200},
              1: {'A': 101, 'B': 100, 'C': 500, 'D': 200},
              2: {'A': 101, 'B': 99, 'C': 520, 'D': 201}}
    return packets, prices


class JournalTests(unittest.TestCase):
    def test_locked_keeps_trade_price_and_restated_refusal_has_no_fee(self):
        packets, prices = sample()
        rows = analyze_journal(packets, prices)['journal.csv'][1]
        self.assertEqual(len(rows), 2 * len(prices) * 2)
        by_key = {(r['tick'], r['security_id'], r['method']): r for r in rows}
        locked = by_key[1, 'A', 'LOCKED']
        self.assertEqual((locked['trade_cents'], locked['valuation_cents'], locked['signed_qty']), (100, 101, 2))
        restated = by_key[1, 'A', 'RESTATED']
        self.assertEqual((restated['execution_quote_cents'], restated['trade_cents'], restated['reason']), (101, None, 'LIMIT'))
        self.assertEqual((restated['signed_qty'], restated['gross_micro'], restated['fee_micro']), (0, 0, 0))
        self.assertEqual(by_key[2, 'B', 'LOCKED']['required_exit'], 'YES')

    def test_buy_and_sell_deltas_reconcile_after_quantity_changes(self):
        packets, prices = sample()
        rows = analyze_journal(packets, prices)['revision_effects.csv'][1]
        by_key = {(r['tick'], r['security_id']): r for r in rows}
        buy = by_key[1, 'A']
        self.assertEqual((buy['quantity_delta'], buy['gross_delta_micro'], buy['fee_delta_micro']), (-2, -2_000_000, -600))
        self.assertEqual((buy['signed_nominal_delta_micro'], buy['quantity_value_delta_micro'], buy['value_delta_micro']),
                         (2_000_000, -2_020_000, -19_400))
        sale = by_key[2, 'B']
        self.assertEqual((sale['quantity_delta'], sale['gross_delta_micro'], sale['fee_delta_micro']), (3, -3_000_000, -900))
        self.assertEqual((sale['signed_nominal_delta_micro'], sale['quantity_value_delta_micro'], sale['value_delta_micro']),
                         (-3_000_000, 2_970_000, -29_100))
        self.assertEqual((buy['quote_changed_this_tick'], by_key[2, 'A']['quote_changed_this_tick']), (1, 0))

    def test_lookahead_counts_and_values_include_unchanged_holding(self):
        packets, prices = sample()
        rows = [r for r in analyze_journal(packets, prices)['lookahead.csv'][1] if r['model'] == 'H']
        zero, one, final = rows
        self.assertEqual((zero['future_prices_global'], zero['future_prices_in_book'], zero['future_orders'], zero['changed_fills']),
                         (4, 3, 2, 2))
        self.assertEqual((zero['trade_flow_delta_micro'], zero['quantity_value_delta_micro'], zero['premature_revaluation_micro'],
                          zero['value_delta_micro']), (-998_500, 950_000, 830_000, 781_500))
        self.assertEqual((one['future_orders'], one['premature_revaluation_micro'], one['value_delta_micro']),
                         (1, 800_000, 770_900))
        self.assertTrue(all(v == 0 for k, v in final.items() if k != 'tick' and isinstance(v, int)))

    def test_changed_accepted_price_has_cost_effect_without_quantity_effect(self):
        result = analyze_journal([packet('A', 0, 1, 105)], {0: {'A': 100}, 1: {'A': 101}})
        row = result['revision_effects.csv'][1][-1]
        self.assertEqual((row['quantity_delta'], row['gross_delta_micro'], row['fee_delta_micro'], row['value_delta_micro']),
                         (0, 10_000, 3, -10_003))
        immediate = result['lookahead.csv'][1][0]
        self.assertEqual((immediate['future_orders'], immediate['changed_fills'], immediate['value_delta_micro']),
                         (1, 0, -3))

    def test_outputs_are_deterministic_and_inputs_are_preserved(self):
        packets, prices = sample()
        saved = copy.deepcopy((packets, prices))
        a = analyze_journal(packets, prices)
        b = analyze_journal(packets[::-1], dict(reversed(list(prices.items()))))
        self.assertEqual(a, b)
        self.assertEqual((packets, prices), saved)
        for fields, rows in a.values():
            self.assertTrue(all(set(row) == set(fields) and row['scope'] == 'SYNTHETIC_ONLY' for row in rows))


if __name__ == '__main__':
    unittest.main()
