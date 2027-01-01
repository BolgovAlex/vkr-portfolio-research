"""Синтетические проверки, полный перебор только на вымышленных данных"""

import sys
import unittest
from fractions import Fraction as Q
from itertools import accumulate, permutations
from operator import mul
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r157 import feed
from r157.results.astra.api import _ceilings, _profile, _third, components


def example():
    # 60 месяцев, ненулевые изменения во втором, третьем и последнем
    months = [Q(1)] * 60
    months[1], months[2], months[-1] = Q(2, 3), Q(2), Q(2, 3)
    blocks = [accumulate(months[i:i + 6], mul, initial=Q(1)) for i in range(55)]
    return tuple(tuple((3 * v).numerator for v in block) for block in blocks)


def direct(a, b, scale):
    g = [v * scale for v in a] + [a[6] * v for v in b[1:]]
    d = [0, 0, 0]
    for j in range(1, 13):
        for i in range(j):
            k = 0 if j <= 6 else 1 if i >= 6 else 2
            d[k] = max(d[k], scale**2 + 3 * g[i] - 4 * g[j])
    return (*d, max(d))


def reference(paths, scale):
    matrix = [[direct(a, b, scale) for b in paths[6:]] for a in paths[:49]]
    return tuple(feed.ceiling(feed.third([[cell[k] for cell in row] for row in matrix]),
                              scale**2) for k in range(4))


class TestComponents(unittest.TestCase):
    def test_false_pass_and_equality(self):
        paths = example()
        # Полная доля допустима по конечной потере и оптимальна по росту
        end_a = sorted(a[-1] for a in paths[:49])
        end_b = sorted(b[-1] for b in paths[6:])
        self.assertEqual(sum(4 * v < 9 for v in end_b), 1)
        self.assertTrue(min(end_a) >= 3)
        slope = sum(1 - Q(9, a * b) for a, b in zip(end_a, reversed(end_b), strict=True))
        # Два произведения (4/3) × 1 и одно 2 × (2/3), прочие равны единице
        self.assertEqual(slope, 3 * Q(1, 4))
        expected = (Q(1), Q(1), Q(1), Q(3, 4))
        self.assertEqual(_ceilings(paths, 3), expected)
        self.assertEqual(reference(paths, 3), expected)
        row = dict(paths=paths, scale=3, cap_d=Q(3, 4), z_r=Q(1))
        self.assertEqual(components((row,)), dict(full=1, separate=0, gap=1,
                                                missed_full=1, missed_r=1))
        for z, missed in ((Q(3, 4), 0), (Q(3, 4) + Q(1, 10**80), 1)):
            self.assertEqual(components((dict(row, z_r=z),))["missed_r"], missed)

    def test_six_assignments(self):
        paths = example()
        bad, contact = [], []
        for perm in permutations((6, 7, 54)):
            d = [direct(paths[i], paths[j], 3) for i, j in zip((0, 1, 3), perm, strict=True)]
            bad.append(sum(v[3] > 9 for v in d))
            contact.append(sum(3 * v[3] > 4 * 9 for v in d))
            for k in range(3):
                self.assertLessEqual(sum(v[k] > 9 for v in d), 2)
        self.assertEqual(sorted(bad), [2, 2, 2, 2, 3, 3])
        self.assertEqual(sorted(contact), [0, 0, 1, 1, 1, 1])

    def test_partition_around_six(self):
        path = (10, 7, 10, 10, 10, 10, 20)
        self.assertEqual(_profile(path, 10), (20, 2, 10, 7))
        self.assertEqual(_profile((10, 11, 12, 12, 12, 12, 7), 10), (7, 8, 12, 7))
        self.assertEqual(_profile((10, 11, 12, 13, 14, 15, 16), 10)[3], 11)
        # Пик на стыке относится ко второму виду, на его счету D = 7/5
        self.assertEqual(_ceilings((path,) * 55, 10), (Q(5, 6), Q(5, 7), Q(1), Q(5, 7)))

    def test_distinct_columns_and_large_scale(self):
        # Сравнение с полным просмотром всех 78 пар отметок по каждой ячейке
        scale = 1 << 1500
        paths = tuple((scale,) + tuple(scale * (4 + ((i + 2) * j + i**2) % 11) // 8
                                      for j in range(1, 7)) for i in range(55))
        self.assertEqual(_ceilings(paths, scale), reference(paths, scale))

    def test_equal_bottlenecks(self):
        for columns in (((8, 8, 8, 8),) * 4,
                        ((7, 4, 1, 2), (7, 4, 1, 2), (7, 3, 1, 1), (7, 3, 1, 1))):
            brute = max(sorted((col[j] for col, j in zip(columns, order, strict=True)),
                               reverse=True)[2] for order in permutations(range(4)))
            self.assertEqual(_third(columns), brute)
            self.assertEqual(feed.third(columns), brute)

    def test_constant_and_invalid(self):
        row = dict(paths=((1,) * 7,) * 55, scale=1, cap_d=Q(1), z_r=Q(1))
        self.assertEqual(components([row]), dict(full=0, separate=0, gap=0, missed_full=0,
                                                 missed_r=0))
        for invalid in (dict(cap_d=Q(1, 2)), dict(scale=0), dict(paths=()), dict(z_r=1.)):
            with self.assertRaises(ValueError):
                components([dict(row, **invalid)])


if __name__ == "__main__":
    unittest.main()
