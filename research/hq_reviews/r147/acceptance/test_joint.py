"""Экономический смысл двух планов на вымышленном счете"""

from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint


def sample(exit_value=0):
    x = (Q(95, 1000),) * 6 + (Q(55, 1000),) * 3
    row = dict(due=Q(0), remaining=Q(3, 4), c=(Q(0),) * len(x), e=Q(exit_value), x=x)
    return dict(**row, **joint.feed.pair(row))


class Sizing(unittest.TestCase):
    def test_receipt_reversal_or_tie(self):
        row = sample(Q(19, 20))
        self.assertGreater(joint.geometry(row), 0)
        zero, half, full = joint.money(row)
        self.assertEqual(zero, 0)
        self.assertEqual(half, 0)
        self.assertGreater(full, 0)

    def test_growth(self):
        row = sample()
        gain = dict(row, r=(0.02,) * 9)
        loss = dict(row, r=(-0.02,) * 9)
        self.assertEqual(joint.signal(gain), joint.signal(loss))
        self.assertGreater(joint.growth(gain), 0)
        self.assertLess(joint.growth(loss), 0)

    def test_bad_limit(self):
        row = sample()
        row["clip"]["margins"] = (Q(0), Q(0), Q(-1, 10**18), Q(0))
        with self.assertRaises(ValueError):
            joint.geometry(row)


if __name__ == "__main__":
    unittest.main()
