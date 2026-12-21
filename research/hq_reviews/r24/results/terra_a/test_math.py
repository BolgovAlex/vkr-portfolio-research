#!/usr/bin/env python3
"""Независимые синтетические проверки общего ряда и точных сумм R24."""
import importlib.util
import itertools
from fractions import Fraction as F
from pathlib import Path
import unittest

MODULE_PATH = Path(__file__).with_name('run.py')
spec = importlib.util.spec_from_file_location('r24_terra_a_run', MODULE_PATH)
if spec is None or spec.loader is None:
    raise RuntimeError('Не найден загрузчик run.py')
run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run)


def expected_from_materialized_ladder(qty, capacity, price, limit, side, radius):
    """Строит каждую искусственную цену и суммирует их без формулы run.py."""
    sign = 1 if side == 'BUY' else -1
    available = sign * (limit - price)
    cap = available if radius == 'LIMIT' else min(available, F(radius) * price / 10000)
    levels = [price] * (capacity // 2) + [price + sign * cap] * (capacity - capacity // 2)
    filled = min(qty, capacity)
    taken = levels[:filled]
    gross = sum(taken, F(0))
    walk = sum((sign * (value - price) for value in taken), F(0))
    fee = gross * F(3, 10000)
    return filled, walk, gross, fee


class SyntheticControl(unittest.TestCase):
    def test_buy_hq_example(self):
        actual = run.control(3, 2, F(100), F(101), 'BUY', 10)
        self.assertEqual(actual, (2, F(1, 10), F(2001, 10), F(6003, 100000)))
        self.assertFalse(any(isinstance(value, float) for value in actual))

    def test_smaller_order_sees_first_price(self):
        smaller = run.control(1, 2, F(100), F(101), 'BUY', 10)
        larger = run.control(3, 2, F(100), F(101), 'BUY', 10)
        self.assertEqual(smaller, (1, F(0), F(100), F(3, 100)))
        self.assertEqual(larger, expected_from_materialized_ladder(3, 2, F(100), F(101), 'BUY', 10))
        self.assertEqual(smaller[2], F(100))

    def test_mirrored_sale(self):
        actual = run.control(3, 2, F(100), F(99), 'SELL', 10)
        self.assertEqual(actual, (2, F(1, 10), F(1999, 10), F(5997, 100000)))
        self.assertFalse(any(isinstance(value, float) for value in actual))

    def test_zero_capacity_and_zero_order(self):
        for side, limit in (('BUY', F(101)), ('SELL', F(99))):
            with self.subTest(side=side):
                self.assertEqual(run.control(3, 0, F(100), limit, side, 10), (0, F(0), F(0), F(0)))
                self.assertEqual(run.control(0, 2, F(100), limit, side, 10), (0, F(0), F(0), F(0)))

    def test_limit_equals_reference_price(self):
        for side in ('BUY', 'SELL'):
            for radius in (0, 1, 10, 100, 'LIMIT'):
                with self.subTest(side=side, radius=radius):
                    self.assertEqual(run.control(3, 2, F(100), F(100), side, radius),
                                     (2, F(0), F(200), F(3, 50)))

    def test_equal_quantities_use_identical_prefix(self):
        for side, limit in (('BUY', F(101)), ('SELL', F(99))):
            with self.subTest(side=side):
                first_book = run.control(2, 5, F(100), limit, side, 100)
                second_book = run.control(2, 5, F(100), limit, side, 100)
                self.assertEqual(first_book, second_book)
                self.assertEqual(first_book[1], 0)

    def test_limit_ties_at_10_and_100_bps(self):
        for side, sign in (('BUY', 1), ('SELL', -1)):
            with self.subTest(side=side):
                ten_bps_limit = F(100) + sign * F(1, 10)
                at_ten = run.control(3, 2, F(100), ten_bps_limit, side, 10)
                at_hundred = run.control(3, 2, F(100), ten_bps_limit, side, 100)
                self.assertEqual(at_ten, at_hundred)
                self.assertEqual(at_ten[1], F(1, 10))
                hundred_bps_limit = F(100) + sign * F(1)
                at_hundred = run.control(3, 2, F(100), hundred_bps_limit, side, 100)
                at_limit = run.control(3, 2, F(100), hundred_bps_limit, side, 'LIMIT')
                self.assertEqual(at_hundred, at_limit)
                self.assertEqual(at_hundred[1], F(1))
                self.assertLess(run.control(3, 2, F(100), hundred_bps_limit, side, 10)[1], at_hundred[1])

    def test_valid_nondecreasing_adverse_ladders(self):
        run.validate_ladder([F(100), F(100), F(1001, 10), F(1001, 10)], F(100), F(101), 'BUY')
        run.validate_ladder([F(100), F(100), F(999, 10), F(999, 10)], F(100), F(99), 'SELL')
        run.validate_ladder([], F(100), F(101), 'BUY')

    def test_rejects_reversed_order(self):
        for side, limit, ladder in (
            ('BUY', F(101), [F(100), F(1002, 10), F(1001, 10)]),
            ('SELL', F(99), [F(100), F(998, 10), F(999, 10)]),
        ):
            with self.subTest(side=side):
                with self.assertRaises(run.Stop):
                    run.validate_ladder(ladder, F(100), limit, side)

    def test_rejects_outside_price_or_limit(self):
        for side, limit, ladder in (
            ('BUY', F(101), [F(100), F(10101, 100)]),
            ('SELL', F(99), [F(100), F(9899, 100)]),
            ('BUY', F(101), [F(9999, 100)]),
            ('SELL', F(99), [F(10001, 100)]),
        ):
            with self.subTest(side=side, ladder=ladder):
                with self.assertRaises(run.Stop):
                    run.validate_ladder(ladder, F(100), limit, side)

    def test_exhaustive_small_step_ladders_against_independent_sum(self):
        for qty, capacity, radius, side in itertools.product(
            range(8), range(8), (0, 1, 10, 100, 'LIMIT'), ('BUY', 'SELL')
        ):
            limit = F(101) if side == 'BUY' else F(99)
            with self.subTest(qty=qty, capacity=capacity, radius=radius, side=side):
                expected = expected_from_materialized_ladder(qty, capacity, F(100), limit, side, radius)
                actual = run.control(qty, capacity, F(100), limit, side, radius)
                self.assertEqual(actual, expected)
                self.assertFalse(any(isinstance(value, float) for value in actual))


if __name__ == '__main__':
    unittest.main(verbosity=2)
