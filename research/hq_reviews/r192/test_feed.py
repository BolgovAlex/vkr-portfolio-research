from fractions import Fraction as F
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import feed


class Common(unittest.TestCase):
    def test_cells(self):
        rows = feed.cells()
        self.assertEqual(len(rows), 15)
        self.assertEqual(sum(r[b]["blocked"] for r in rows for b in feed.BOOKS), 1044)
        self.assertEqual(rows[0]["B"]["nav"], feed.Decimal("72459.295834"))
        self.assertTrue(
            all(
                r[b]["blocked"] == 0
                for r in rows
                if r["access"] == "published"
                for b in feed.BOOKS
            )
        )

    def test_margins(self):
        vertices = feed.vertices()
        self.assertEqual(len(set(vertices)), 108)
        self.assertEqual(len(vertices), 108)
        for z in vertices + list(feed.benchmarks().values()):
            self.assertEqual(len(z), 15)
            self.assertGreaterEqual(min(z), 0)
            self.assertEqual(tuple(sum(z[i : i + 5]) for i in (0, 5, 10)), feed.MARKET)
            self.assertEqual(sum(z[::5]), F(1, 2))
            for a, b in ((1, 3), (1, 4), (2, 3), (2, 4)):
                self.assertEqual(sum(z[a::5]) + sum(z[b::5]), F(1, 4))

    def test_endpoints(self):
        v = feed.vertices()
        series = [2 * sum(w[1::5] + w[2::5]) for w in v]
        self.assertEqual((series.count(0), series.count(1)), (18, 18))
        self.assertEqual(max(sum(p > 0 for p in w) for w in v), 6)
        with self.assertRaises(ValueError):
            feed.mean([1, 2], v[0])


if __name__ == "__main__":
    unittest.main()
