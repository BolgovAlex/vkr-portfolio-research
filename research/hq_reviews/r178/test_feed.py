"""Опорные границы архива и знак без округления"""

from pathlib import Path
import sys
import unittest
from fractions import Fraction as Q

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r178 import feed


class TestArchive(unittest.TestCase):
    def test_calendar(self):
        self.assertEqual(len(list(feed.cases())), 18)
        for pair, horizon, s in feed.cases():
            self.assertEqual(sum(p.months for p in s), horizon)
            self.assertEqual(feed.total(s), s[-1].left.closing / s[-1].right.closing)
            self.assertEqual(sum(12 - p.left.ready for p in s if p.months == 12), 65)

    def test_2019(self):
        a, b, c = [feed.series("H-M", n) for n in (264, 270, 300)]
        self.assertEqual(a, b[:-1])
        self.assertEqual(a, c[:22])
        self.assertEqual(b[-1].months, 6)
        self.assertEqual(b[-1].left.start, c[22].left.start)
        self.assertIsNone(b[-1].left.fees)
        self.assertEqual(c[-1].left.phase, "FLAT")
        with self.assertRaises(ValueError):
            feed.total(())

    def test_precision(self):
        r = Q(10**18 + 1, 10**18)
        self.assertEqual(feed.log_bp(r), "0.00000000")
        self.assertEqual((feed.sign(r), feed.sign(1 / r), feed.sign(Q(1))), (1, -1, 0))


if __name__ == "__main__":
    unittest.main()
