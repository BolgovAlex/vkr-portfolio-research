from pathlib import Path
import sys, unittest
from math import fsum

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r142 import feed


class TestFeed(unittest.TestCase):
    def test_intermediate(self):
        # Третья прямая попадает в худшие только между концами
        x = (0.5, 0, 0.375) + (0.0,) * 17
        y = (0.0, 0.5, 0.375) + (0.0,) * 17
        w = feed.integral(x, y)
        self.assertEqual(w[:3], (0.25, 0.25, 0.5))
        self.assertEqual(w, feed.integral(y, x))

    def test_ties(self):
        a = (1.0, 1.0) + (0.0,) * 23
        self.assertEqual(feed.integral(a, a), feed.tail(a)[1])
        self.assertAlmostEqual(fsum(feed.integral([0.4] * 23, [0.0] * 23)), 1.0)
        self.assertAlmostEqual(feed.mean(1.0, 1.0), 1.0)

    def test_key(self):
        rows = list(zip(feed.DAYS[:-1], feed.DAYS[1:], strict=True))
        book = dict(g=[1.0] * 270, loss=[0.0] * 259)
        rows[0], rows[1] = rows[1], rows[0]
        with self.assertRaisesRegex(ValueError, "Ключ"):
            feed.verify_windows(book, rows)


if __name__ == "__main__":
    unittest.main()
