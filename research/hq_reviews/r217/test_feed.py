"""Календарь на искусственных примерах и границы измерения"""

from pathlib import Path
from itertools import combinations
import unittest, sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r217 import feed as f


class Cases(unittest.TestCase):
    def test_small(self):
        for m, width in ((8, 3), (12, 4), (13, 5), (11, 6)):
            exact = {
                u
                for u in combinations(range(m - width + 1), m // width)
                if all(b - a >= width for a, b in zip(u, u[1:]))
            }
            got = list(f.selections(m, width))
            self.assertEqual(len(exact), len(got))
            self.assertEqual(exact, set(got))

    def test_full(self):
        it = f.selections()
        self.assertEqual(next(it), f.CALENDAR)
        self.assertEqual(f.N, 376740)
        self.assertEqual(sum(1 for _ in it), f.N - 1)
        self.assertEqual(f.SIZE * f.WIDTH + f.SLACK, f.MONTHS)

    def test_edge(self):
        self.assertEqual(f.sign(2200, 22), 0)
        self.assertEqual(f.sign(-2201, 22), -1)
        self.assertEqual(f.sign(2201, 22), 1)
        with self.assertRaises(ValueError):
            list(f.selections(2, 3))


if __name__ == "__main__":
    unittest.main()
