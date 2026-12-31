"""Вымышленные состояния на двух разных границах"""

from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint


def sample(due=False, exit_value=0):
    history = [Q(120)] + [Q(100)] * 11 if due else [Q(120), Q(100)]
    x = (Q(9, 100),) * 8
    return joint.feed.prepare(
        dict(
            book="H",
            day="a",
            end="b",
            ready=True,
            history=history,
            D=Q(9, 10),
            x=x,
            c=(Q(0),) * 8,
            e=Q(exit_value),
        )
    )


class Horizons(unittest.TestCase):
    def test_timing(self):
        expiring = sample(True)
        open_year = sample()
        self.assertTrue(joint.decision(expiring)["early_reject"])
        self.assertFalse(joint.decision(open_year)["early_reject"])
        self.assertGreater(expiring["guard"]["stock"], open_year["guard"]["stock"])

    def test_receipts(self):
        row = sample(False, Q(19, 20))
        self.assertLess(joint.cash_limit(row, 0), joint.cash_limit(row, 50))
        self.assertTrue(joint.price(row))

    def test_signal(self):
        row = sample()
        hold = dict(row, r=(0.0,) * 8)
        loss = dict(row, r=(-1.0,) * 8)
        self.assertEqual(joint.signal(hold), joint.signal(loss))
        self.assertFalse(joint.evaluate(hold)["outside"])
        self.assertTrue(joint.evaluate(loss)["outside"])
        self.assertGreater(joint.evaluate(loss)["shortfall"], 0)


if __name__ == "__main__":
    unittest.main()
