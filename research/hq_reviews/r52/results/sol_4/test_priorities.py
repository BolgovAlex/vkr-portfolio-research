"""Проверки очередей на малых линейных формах"""

import json
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r52.results.sol_4.priorities import (  # noqa: E402
    NEG_INF, NO_STRICT_SIGN, analyze_priorities,
)


PRICES = {key: {'value': 10, 'low': 0, 'high': 20, 'symbol': key[-1]} for key in ('P:A', 'P:B', 'P:C')}
A, B, C = PRICES


def claim(constant, coefficients, sign=1):
    return {'constant_micro': constant, 'coefficients': coefficients, 'sign': sign}


class PrioritiesTest(unittest.TestCase):
    def test_strict_touch_requires_next_price(self):
        forms = {'TOUCH': claim(-10, {A: 1, C: 1})}
        output = analyze_priorities(PRICES, forms, {'Q': (B, A, C)}, {'BAND20': 'OK'})
        summary = output['priorities.csv'][1][0]
        self.assertEqual((summary['first_sufficient_prices'], summary['minimum_prices']), (3, 2))
        self.assertEqual(summary['excess_requests'], 1)
        prefix_rows = output['priority_prefixes.csv'][1]
        self.assertEqual([row['TOUCH_margin_micro'] for row in prefix_rows], [-10, -10, 0, 10])
        witness = output['priority_witnesses.csv'][1][0]
        self.assertEqual((witness['confirming_key'], witness['confirming_symbol']), (C, 'C'))
        self.assertEqual(witness['preceding_prefix_prices'], 2)
        self.assertEqual(witness['preceding_margin_micro'], 0)
        self.assertEqual(witness['witness_oriented_micro'], 0)
        self.assertEqual(json.loads(witness['price_vector_json']), {A: 10, B: 10, C: 0})

    def test_open_unbounded_prefix_has_finite_failure(self):
        forms = {'NEGATIVE_COEFFICIENT': claim(15, {C: -1})}
        output = analyze_priorities(PRICES, forms, {'Q': (A, B, C)}, {'OPEN': 'OK'})
        summary = output['priorities.csv'][1][0]
        self.assertEqual((summary['first_sufficient_prices'], summary['minimum_prices']), (3, 1))
        self.assertEqual(summary['excess_requests'], 2)
        witness = output['priority_witnesses.csv'][1][0]
        self.assertEqual(witness['preceding_margin_micro'], NEG_INF)
        vector = json.loads(witness['price_vector_json'])
        self.assertTrue(all(isinstance(value, int) and value >= 0 for value in vector.values()))
        self.assertEqual((vector[A], vector[B]), (10, 10))
        self.assertLessEqual(15 - vector[C], 0)
        self.assertEqual(witness['witness_oriented_micro'], 15 - vector[C])

    def test_incompatible_mode_and_input_tie_keep_separate_statuses(self):
        output = analyze_priorities(PRICES, {'TIE': claim(0, {}, sign=0)}, {'Q': (B, A, C)},
                                    {'OPEN': 'OK', 'BAND20': 'INCOMPATIBLE'})
        for name in ('priorities.csv', 'priority_witnesses.csv'):
            self.assertEqual([row['status'] for row in output[name][1]], [NO_STRICT_SIGN, 'INCOMPATIBLE'])
        prefixes = output['priority_prefixes.csv'][1]
        self.assertEqual([row['TIE_margin_micro'] for row in prefixes],
                         [NO_STRICT_SIGN] * 4 + ['INCOMPATIBLE'] * 4)

    def test_negative_initial_sign_and_ascii_witness_tie(self):
        forms = {'Z': claim(2, {A: -1}, sign=-1), 'A': claim(2, {A: -1}, sign=-1)}
        output = analyze_priorities(PRICES, forms, {'Q': (C, B, A)}, {'BAND20': 'OK'})
        self.assertEqual([row['excess_requests'] for row in output['priorities.csv'][1]], [2, 2])
        witness = output['priority_witnesses.csv'][1][0]
        self.assertEqual(witness['claim'], 'A')
        self.assertEqual(witness['witness_value_micro'], 2)
        self.assertEqual(witness['witness_oriented_micro'], -2)

    def test_already_proved_at_empty_prefix_has_no_predecessor(self):
        output = analyze_priorities(PRICES, {'FREE': claim(1, {})}, {'Q': (A, B, C)}, {'OPEN': 'OK'})
        summary = output['priorities.csv'][1][0]
        self.assertEqual((summary['first_sufficient_prices'], summary['minimum_prices']), (0, 0))
        self.assertEqual(output['priority_witnesses.csv'][1][0]['status'], 'NO_PRECEDING_PREFIX')

    def test_queue_must_be_full_permutation(self):
        with self.assertRaises(ValueError):
            analyze_priorities(PRICES, {'FREE': claim(1, {})}, {'BAD': (A, A, B)}, {'OPEN': 'OK'})


if __name__ == '__main__':
    unittest.main()
