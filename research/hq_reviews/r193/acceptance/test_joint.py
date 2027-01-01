from fractions import Fraction as F
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint as j


class Joint(unittest.TestCase):
    def test_strict_boundary(self):
        for v in (j.STEP, 1 / j.STEP):
            self.assertFalse(j.inside(v, 12))
            self.assertTrue(j.inside(v, 13))
        self.assertTrue(j.inside(F(1), 1))

    def test_wrap(self):
        factors = [F(11, 10), F(4, 5), F(11, 10)]
        windows = [("a", "b"), ("b", "c"), ("c", "d")]
        plain, wrap = [j.bounds("T", windows, factors, k) for k in (False, True)]
        self.assertEqual(plain[1]["starts"], 2)
        self.assertEqual(wrap[1]["starts"], 3)
        self.assertEqual(wrap[1]["high_wrap"], 1)
        self.assertEqual(wrap[-1]["low_bp"], plain[-1]["high_bp"])

    def test_cutoff(self):
        books = j.feed.books()
        left, right = books["H"], books["M1"]
        periods = j.feed.intervals(left)
        a, b = left["nav"], right["nav"]
        for circular in (False, True):
            rows = j.bounds(
                "M1",
                periods,
                [F(a[y]) * F(b[x]) / (F(a[x]) * F(b[y])) for x, y in periods],
                circular,
            )
            self.assertEqual(j.cutoff(rows), 3)
            self.assertEqual(rows[1]["low_start"], "2018-11-01")
            self.assertFalse(rows[1]["all_inside"])
        self.assertIsNone(j.cutoff([dict(months=1, all_inside=0)]))


if __name__ == "__main__":
    unittest.main()
