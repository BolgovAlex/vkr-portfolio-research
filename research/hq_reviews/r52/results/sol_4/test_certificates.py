"""Проверки минимальности, порядка ключей и допустимости вектора"""

import sys
import unittest
from itertools import combinations
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r52.results.sol_4.certificates import (
    adverse_losses,
    best_margin_at_count,
    counterexample,
    margin,
    minimum_keys,
    value_at,
)


def price(value, low=0, high=10):
    return {'value': value, 'low': low, 'high': high, 'symbol': 'S'}


class CertificatesTest(unittest.TestCase):
    def test_lexicographically_first_minimum_is_not_the_largest_losses(self):
        prices = {'C': price(4), 'A': price(3), 'B': price(6)}
        claim = {'constant_micro': -7, 'coefficients': {'A': 1, 'B': 1, 'C': 1}, 'sign': 1}
        self.assertEqual(minimum_keys(claim, prices, 'BAND20'), ('A', 'B'))
        self.assertEqual(best_margin_at_count(claim, prices, 'BAND20', 1), -1)
        self.assertEqual(margin(claim, prices, 'BAND20', ('A', 'C')), 0)
        self.assertEqual(counterexample(claim, prices, 'BAND20', ('A', 'C')), {'A': 3, 'B': 0, 'C': 4})

    def test_equal_best_margin_requires_one_more_fixed_price(self):
        prices = {'A': price(2), 'B': price(5), 'C': price(5)}
        claim = {'constant_micro': -7, 'coefficients': {'A': 1, 'B': 1, 'C': 1}, 'sign': 1}
        self.assertEqual(minimum_keys(claim, prices, 'BAND20'), ('B', 'C'))
        claim['constant_micro'] = -5
        self.assertEqual(best_margin_at_count(claim, prices, 'BAND20', 1), 0)
        self.assertEqual(minimum_keys(claim, prices, 'BAND20'), ('A', 'B'))

    def test_open_negative_weight_is_mandatory_even_at_zero_saved_price(self):
        prices = {'A': price(0), 'B': price(4), 'C': price(10)}
        claim = {'constant_micro': -11, 'coefficients': {'A': -2, 'B': 3, 'C': 1}, 'sign': 1}
        self.assertEqual(adverse_losses(claim, prices, 'OPEN'), {'A': None, 'B': 12, 'C': 10})
        self.assertIsNone(best_margin_at_count(claim, prices, 'OPEN', 0))
        self.assertEqual(best_margin_at_count(claim, prices, 'OPEN', 1), -11)
        self.assertEqual(minimum_keys(claim, prices, 'OPEN'), ('A', 'B'))
        self.assertIsNone(margin(claim, prices, 'OPEN', ('B',)))
        witness = counterexample(claim, prices, 'OPEN', ('B',))
        self.assertEqual(witness, {'A': 1, 'B': 4, 'C': 0})
        self.assertEqual(value_at(claim, witness), -1)

    def test_negative_sign_uses_opposite_band_edges(self):
        prices = {'P': price(2, 1, 5), 'Q': price(4, 1, 5)}
        claim = {'constant_micro': 0, 'coefficients': {'P': 2, 'Q': -3}, 'sign': -1}
        self.assertEqual(adverse_losses(claim, prices, 'BAND20'), {'P': 6, 'Q': 9})
        self.assertEqual(margin(claim, prices, 'BAND20', ()), -7)
        self.assertEqual(counterexample(claim, prices, 'BAND20', ()), {'P': 5, 'Q': 1})
        self.assertEqual(minimum_keys(claim, prices, 'BAND20'), ('Q',))
        with self.assertRaises(ValueError):
            counterexample(claim, prices, 'BAND20', ('Q',))

    def test_guarantee_without_prices_and_original_tie(self):
        prices = {'A': price(3)}
        claim = {'constant_micro': 1, 'coefficients': {'A': 1}, 'sign': 1}
        self.assertEqual(minimum_keys(claim, prices, 'OPEN'), ())
        self.assertEqual(best_margin_at_count(claim, prices, 'OPEN', 0), 1)
        claim.update(constant_micro=-3, sign=0)
        self.assertIsNone(minimum_keys(claim, prices, 'OPEN'))

    def test_lexicographic_result_and_count_proof_match_small_exhaustive_search(self):
        prices = {'D': price(7), 'A': price(2), 'B': price(8), 'C': price(4)}
        coefficients = {'A': 3, 'B': -1, 'C': -2, 'D': 1}
        for mode in ('OPEN', 'BAND20'):
            for constant in range(-15, 16):
                claim = {'constant_micro': constant, 'coefficients': coefficients, 'sign': 1}
                saved = value_at(claim, {key: p['value'] for key, p in prices.items()})
                claim['sign'] = (saved > 0) - (saved < 0)
                if saved == 0:
                    continue
                strict = []
                with self.subTest(mode=mode, constant=constant):
                    for count in range(len(prices) + 1):
                        candidates = list(combinations(sorted(prices), count))
                        scored = [(keys, margin(claim, prices, mode, keys)) for keys in candidates]
                        finite = [result for _, result in scored if result is not None]
                        self.assertEqual(best_margin_at_count(claim, prices, mode, count), max(finite, default=None))
                        strict.extend(keys for keys, result in scored if result is not None and result > 0)
                    self.assertEqual(minimum_keys(claim, prices, mode), strict[0])


if __name__ == '__main__':
    unittest.main()
