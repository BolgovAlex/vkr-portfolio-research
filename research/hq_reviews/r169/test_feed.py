"""Контроль смены активного порога на искусственных законах"""

from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r169 import feed


class Checks(unittest.TestCase):
    def test_interior(self):
        h = [Q(".04")] * 50
        b = [Q(".10")] + [0] * 49
        r, t = feed.risks(h, b)
        self.assertEqual(
            (r["MAX"], r["MIX"], r["ROBUST"], t),
            (Q(".04"), Q(".052"), Q(31, 490), Q(19, 490)),
        )
        self.assertEqual(feed.risks(b, h)[0]["ROBUST"], r["ROBUST"])

    def test_atoms(self):
        r, t = feed.risks([Q("-.01")] * 50, [Q("-.01")] * 50)
        self.assertEqual(set(r.values()), {Q("-.01")})
        self.assertEqual(t, Q("-.01"))
        self.assertRaises(ValueError, feed.risks, [0], [0, 1])

    def test_cash(self):
        book = dict(x=(Q(".08"),), c=(Q(".03"),), e=Q(".02"))
        a = feed.trade(book, 0)
        self.assertEqual((a["sales"], a["cash"]), (Q(".05"), 1 - Q(".05") * feed.F))
        b = feed.trade(book, 10000)
        self.assertTrue(feed.fits(b, feed.BUDGET - b["fee"]))
        self.assertFalse(feed.fits(b, feed.BUDGET))
        self.assertRaises(ValueError, feed.trade, book, 10001)

    def test_cap(self):
        book = dict(
            x=(Q(".1"),), c=(Q(0),), e=Q(0), risk=dict.fromkeys(feed.ARMS, Q(0))
        )
        self.assertEqual(set(feed.choose(book).values()), {9999})
        self.assertRaises(ValueError, feed.raw_loss, [1], [None])


if __name__ == "__main__":
    unittest.main()
