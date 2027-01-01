"""Порог лота, округление продаж и недостающая отметка"""

import sys
import unittest
from fractions import Fraction as Q
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r165 import feed


class OrderTests(unittest.TestCase):
    def test_rounding_can_fail(self):
        r = feed.account((0, 10), (Q("0.09999"), Q(".01")), (Q(".1"),) * 2)
        p = feed.plans(r)
        self.assertEqual(p["FLOOR"]["A"], Q(".9999"))
        self.assertEqual(p["FLOOR"]["q"], (1, 9))
        self.assertFalse(p["FLOOR"]["ok"])
        self.assertEqual(p["STEP"]["q"], (0, 9))

    def test_tied_thresholds_and_staging(self):
        r = feed.account((0, 0), (Q(".01"),) * 2, (Q(".1"),) * 2, Q(".86"))
        p = feed.descend(r)
        self.assertEqual((p["q"], p["steps"]), ((9, 9), 1))
        self.assertEqual((p["first"], p["second"]), ((6, 6), (3, 3)))
        self.assertEqual(p["after"] + p["invested"], p["B"])

    def test_missing(self):
        s = dict(c=(0, 0), x=(0.09, 0.08), e=0, fee=0, nav=100000)
        marks = ((Q(100), "OK"), (None, "NO_PATH"))
        partial = feed.prepare(s, marks, True)
        self.assertEqual(partial["status"], "PARTIAL")
        self.assertEqual(partial["variants"]["V"]["w"], (Q(".09"),))
        self.assertEqual(
            feed.prepare(dict(s, c=(0, 0.01)), marks, True)["status"], "STOP"
        )
        self.assertEqual(feed.prepare(s, marks, False)["status"], "IDLE")

    def test_no_orders(self):
        r = feed.account((), (), ())
        for p in feed.plans(r).values():
            self.assertTrue(p["ok"])
            self.assertEqual(p["after"], 1)


if __name__ == "__main__":
    unittest.main()
