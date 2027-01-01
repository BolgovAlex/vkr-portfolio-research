from pathlib import Path
from fractions import Fraction as Q
from itertools import permutations
import sys, unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r157 import feed as f


class Examples(unittest.TestCase):
    def test_cover(self):
        for matrix in (
            ((3, 3, 3), (4, 1, 1), (4, 1, 1)),
            ((0, 3, -5, 2), (4, 7, 9, 0), (6, 2, 2, 6), (7, 8, 2, 3)),
        ):
            n = len(matrix)
            exact = max(
                sorted((matrix[i][j] for i, j in enumerate(perm)), reverse=True)[2]
                for perm in permutations(range(n))
            )
            self.assertEqual(f.third(matrix), exact)

    def test_persistent_peak(self):
        path = [Q(1), Q(3, 2), Q(1), Q(9, 8)]
        terminal, start, dd = f.stresses(path)
        self.assertLess(terminal, 0)
        self.assertEqual(start, 0)
        self.assertEqual(dd, Q(3, 2))
        self.assertEqual(f.ceiling(dd.numerator, dd.denominator), Q(2, 3))
        self.assertEqual(Q(2, 3) * dd, 1)

    def test_paths(self):
        history = tuple(
            [
                Q(5, 4),
                Q(1),
                Q(1),
                Q(1),
                Q(1),
                Q(1),
                Q(1),
                Q(3, 4),
                Q(1),
                Q(1),
                Q(1),
                Q(5, 4),
            ]
            * 5
        )
        paths, u = f.blocks(history)
        s, d = f.matrices(paths, u)
        for i, j in ((0, 0), (0, 1), (14, 33), (48, 0), (48, 48)):
            a, b = paths[i], paths[6 + j]
            direct = tuple(Q(x, u) for x in a) + tuple(
                Q(a[-1] * x, u * u) for x in b[1:]
            )
            t, y, z = f.stresses(direct)
            self.assertEqual((s[i][j], d[i][j]), (y * u * u, z * u * u))
            self.assertLessEqual(t, y)
            self.assertLessEqual(y, z)
        self.assertEqual(d[0][0], u * u)

    def test_flat(self):
        history = (Q(1),) * 60
        row = f.base.origin(history, 60)
        plan = f.extend(f.sizing.size(row, Q(0)), history)
        self.assertEqual(plan["cap_d"], 1)
        self.assertEqual(plan["z_d"], 0)
        self.assertFalse(plan["cut_d"])

    def test_strict_derivative(self):
        row = {"diff": (2, -1), "den": 2}
        self.assertFalse(f.smaller(row, Q(1), Q(1, 2)))
        self.assertTrue(f.smaller(row, Q(1), Q(1, 2) - Q(1, 10**40)))
        with self.assertRaises(ValueError):
            f.smaller(row, Q(1, 2), Q(1))


if __name__ == "__main__":
    unittest.main()
