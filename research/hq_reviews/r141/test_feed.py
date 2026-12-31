from math import fsum
from pathlib import Path
import sys, unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r141 import feed


class Base(unittest.TestCase):
    def test_calendar(self):
        self.assertEqual(feed.N, 270)
        self.assertEqual(feed.old.DAYS[feed.N], "2019-06-28")
        self.assertEqual(feed.annual([0.75] + [1.0] * 12), (0.25, 0.0))
        with self.assertRaises(ValueError):
            feed.annual([1.0] * 11 + [0])

    def test_weights(self):
        x = [0.5, 0.4, 0.4] + [0] * 22
        q, w = feed.tail(x)
        self.assertEqual(q, 0.4)
        self.assertEqual(w[:3], (0.8, 0.1, 0.1))
        self.assertAlmostEqual(feed.average(x, w), 0.48)
        self.assertEqual(feed.tail([0.5] + [0] * 19)[0], 0)
        self.assertEqual(fsum(feed.tail([-0.1] * 259)[1]), 1.0)

    def test_missing(self):
        day, end = feed.old.DAYS[:2]
        prefix = dict(job=dict(ready=True, day=day, end=end), books={"H": {}})
        close = dict(day=day, end=end, books={"H": dict(missing_weight=0.001)})
        with self.assertRaisesRegex(ValueError, "Подстановка"):
            feed.assemble([("signal", prefix), ("close", close)])


if __name__ == "__main__":
    unittest.main()
