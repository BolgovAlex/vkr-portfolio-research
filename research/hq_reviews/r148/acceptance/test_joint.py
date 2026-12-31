"""Вымышленный счет с крупным обязательным выходом"""

from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint


def sample():
    return joint.feed.prepare(
        dict(
            book="H",
            day="a",
            end="b",
            ready=True,
            history=(Q(100000),),
            D=Q(3, 4),
            x=(Q(7, 100),) * 8,
            c=(Q(1, 10),) * 4 + (Q(0),) * 4,
            e=Q(55, 100),
        )
    )


class Money(unittest.TestCase):
    def test_retention(self):
        s = sample()
        best, control, extra = joint.choice(s, 0)
        self.assertEqual(best["buys"], control["buys"])
        self.assertEqual(best["free"], 0)
        self.assertGreater(extra, 0)
        self.assertLess(best["sells"], control["sells"])
        self.assertTrue(joint.price(s))

    def test_threshold(self):
        s = sample()
        self.assertTrue(0 < joint.funding(s) <= Q(1, 2))
        s["plans"][50]["best"]["stock"] -= Q(1, 10**18)
        with self.assertRaises(ValueError):
            joint.funding(s)

    def test_close(self):
        s = sample()
        best, control, _ = joint.choice(s, 0)
        gain = dict(s, r=(0.02,) * 8)
        loss = dict(s, r=(-0.02,) * 8)
        self.assertEqual(joint.signal(gain), joint.signal(loss))
        self.assertGreater(joint.change(gain, best, control)[0], 0)
        self.assertLess(joint.change(loss, best, control)[0], 0)


if __name__ == "__main__":
    unittest.main()
