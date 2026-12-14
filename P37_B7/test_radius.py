"""Независимый прямой выбор на целых сетках. Запуск python -B test_radius.py."""

from fractions import Fraction as Q
from itertools import product
import unittest

if __package__:
    from .radius import radius, radius_from_stats, witness_at
else:
    from radius import radius, radius_from_stats, witness_at


def pick(x, e):
    """Индекс первого допущенного ключа в полосе. Все операции точные."""
    eligible = [i for i in range(len(x)) if x[i] > e]
    if eligible:
        best = max(x[i] for i in eligible)
        for i in eligible:
            if x[i] + e >= best:
                return i
    return None


def profiles(n_max):
    for n in range(n_max + 1):
        yield from product(range(-2, 15, 2), repeat=n)


def corner_change(x, e, r):
    before = pick(x, e)
    return any(pick(y, e) != before for y in product(*[(s - r, s + r) for s in x]))


class TestRadius(unittest.TestCase):
    def check_witness(self, x, e, delta, witness):
        self.assertIsNotNone(witness)
        self.assertEqual(len(witness), len(x))
        self.assertTrue(all(abs(a - b) == delta for a, b in zip(x, witness)))
        self.assertNotEqual(pick(x, e), pick(witness, e))

    def test_strict_and_inclusive(self):
        for x, e, r, closed in [
            ((), 2, None, False),
            ((-1,), 2, 3, False),         # возврат
            ((2,), 2, 0, False),
            ((6,), 2, 4, True),           # потеря допуска
            ((6, 4), 2, 2, False),        # выход из полосы
            ((6, 8), 2, 0, False),
            ((3, 3), 2, 1, True),         # события 1 и 2
            ((4, 8), 2, 1, True),         # лучший ключ попал в полосу
            ((4, 6), 4, 0, False),
            ((2, 8), 4, 2, False),        # лучший ключ еще на пороге
            ((2, 10), 4, 2, False),       # равенство на обеих границах
            ((6, 8, 9), 2, Q(1, 2), True),  # события 2 и 3
        ]:
            with self.subTest(x=x, e=e):
                result = radius(iter(x), e)
                self.assertEqual((result.limit, result.attained), (r, closed))
                if r is None:
                    self.assertIsNone(result.delta)
                    self.assertIsNone(result.witness)
                    self.assertIsNone(witness_at(x, e, 10**80))
                    continue
                self.assertIsInstance(result.limit, Q)
                self.assertEqual(result.delta, r if closed else r + Q(e, 2))
                self.check_witness(x, e, result.delta, result.witness)
                eps = Q(1, 10**80)
                if r:
                    self.assertIsNone(witness_at(x, e, r - eps))
                self.assertEqual(witness_at(x, e, r) is not None, closed)
                self.check_witness(x, e, r + eps, witness_at(x, e, r + eps))

    def test_corners(self):
        cases = changes = 0
        for x in profiles(4):
            for r in range(7):
                observed = corner_change(x, 4, r)
                witness = witness_at(x, 4, r)
                self.assertEqual(observed, witness is not None, (x, r))
                if observed:
                    self.check_witness(x, 4, r, witness)
                cases += 1
                changes += observed
        self.assertEqual((cases, changes), (51667, 31132))

    def test_interior(self):
        cubes = points = 0
        for x in profiles(3):
            result = radius(x, 4)
            before = pick(x, 4)
            for r in range(1, 7):
                # Шкала удвоена. Проверяются все 5^n точек, включая
                # центр, внутренние точки и точки на гранях.
                axes = [range(2 * s - 2 * r, 2 * s + 2 * r + 1, r) for s in x]
                changed = False
                for y in product(*axes):
                    changed |= pick(y, 8) != before
                    points += 1
                predicted = result.limit is not None and (
                    r > result.limit or (r == result.limit and result.attained)
                )
                self.assertEqual(changed, predicted, (x, r))
                cubes += 1
        self.assertEqual((cubes, points), (4920, 559176))

    def test_boundaries(self):
        # На этой сетке все конечные границы кратны половине.
        # Умножение на 4 дает точные проверки слева, на границе и справа.
        for x in profiles(4):
            if not x:
                continue
            result = radius(x, 4)
            h = 4 * result.limit
            self.assertEqual(h.denominator, 1)
            h = h.numerator
            scaled = tuple(4 * s for s in x)
            if h > 0:
                self.assertFalse(corner_change(scaled, 16, h - 1), x)
            self.assertEqual(corner_change(scaled, 16, h), result.attained, x)
            self.assertTrue(corner_change(scaled, 16, h + 1), x)
            self.check_witness(x, 4, result.delta, result.witness)

    def test_shared_error(self):
        x, e = (6, 4), 2
        # В кубе решение меняется при delta > 2. При общем сдвиге
        # разность постоянна и 6 + t > 2 для любого |t| < 4.
        self.assertEqual(radius(x, e).limit, 2)
        self.check_witness(x, e, 3, witness_at(x, e, 3))
        for t in (-3, 0, 3):
            self.assertEqual(pick((6 + t, 4 + t), e), 0)
        self.assertIsNone(pick((6 - 4, 4 - 4), e))

    def test_scale_and_statistics(self):
        for e in (Q(1, 10**9), Q.from_float(1e-9), Q(1, 2**1074), 2**1500):
            x = (3 * e, 4 * e, 4 * e + Q(e, 2))
            result = radius(x, e)
            self.assertEqual((result.limit, result.attained), (Q(e, 4), True))
            self.assertEqual(radius_from_stats(x[1], x[2], x[2], x[0], e), (Q(e, 4), True))
        self.assertEqual(radius_from_stats(None, -5, None, None, 2), (Q(7), False))
        self.assertEqual(radius_from_stats(None, None, None, None, 2), (None, False))

    def test_invalid_inputs(self):
        for args in [(1, 1, None, None, 2), (None, 3, None, None, 2),
                     (3, 6, 6, None, 2), (3, 5, 3, None, 2), (3, 3, 3, 3, 2),
                     (3, 3, None, 2, 2), (3, 3, 1, 2, 2)]:
            with self.assertRaises(ValueError):
                radius_from_stats(*args)
        with self.assertRaises(ValueError):
            witness_at((3,), 2, -1)
        with self.assertRaises(ValueError):
            radius((3,), 0)
        for bad in (1.0, False, None, "1"):
            with self.assertRaises(TypeError):
                radius((bad,), 1)


if __name__ == "__main__":
    unittest.main()
