"""Риск неизвестных позиций и граница цены"""

import sys
import unittest
from fractions import Fraction as Q
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r166 import feed


class FrozenTest(unittest.TestCase):
    def test_strict_vs_hard_limit(self):
        r = feed.account((0,), (Q(".01"),), (Q(".1"),), Q(".87"), [(Q(".08"), 0)])
        p = feed.package(r)
        self.assertEqual((p["first"], p["second"]), ((4,), (5,)))
        self.assertTrue(p["action"])
        self.assertEqual(feed.failures(r, p, "TARGET", 100), {"frozen"})
        self.assertFalse(feed.failures(r, p, "LIMIT", 100))
        self.assertIsNone(feed.radius(r, p, "TARGET"))

    def test_mixed_corner(self):
        r = feed.account((), (), (), 0, [(Q(".099"), Q(".1")), (Q(".09"), Q(".1"))])
        p = feed.package(r)
        self.assertFalse(p["action"])
        self.assertLess(Q(".099") * Q("1.011"), Q(".1") * (1 + Q(".011") * r["U"]))
        self.assertEqual(feed.failures(r, p, "LIMIT", 110), {"frozen"})
        self.assertEqual(feed.radius(r, p, "LIMIT"), Q(".001") / Q(".0981"))

    def test_zero_radius(self):
        r = feed.account((), (), (), 0, [(Q(".1"), Q(".1"))])
        p = feed.package(r)
        self.assertEqual(feed.radius(r, p, "TARGET"), 0)
        self.assertFalse(feed.failures(r, p, "TARGET", 0))
        self.assertTrue(feed.failures(r, p, "TARGET", 1))

    def test_old_vs_new(self):
        src = dict(c=(0, 0.03), x=(0.07, 0.08), e=0, fee=0, nav=100000)
        self.assertIsNone(feed.prepare(src, [(None, "MARK"), (Q(50), "OK")], True))
        old = feed.prepare(src, [(Q(50), "OK"), (None, "MARK")], True)
        self.assertEqual(old["frozen"], ((Q(".03"), Q(".08")),))
        self.assertEqual(old["m"], (0,))


if __name__ == "__main__":
    unittest.main()
