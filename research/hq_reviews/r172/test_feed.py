"""Примеры на вымышленных составах с нулевой и положительной долей"""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r172 import feed
from r172.feed import Q


class Example(unittest.TestCase):
    def test_equal(self):
        paths = {k: ((Q("-0.8"), Q("0.1")),) * 20 for k in feed.LAWS}
        x = feed.composition((Q(".1"), Q(0)), paths)
        y = feed.composition((Q(0), Q(".1")), paths)
        p = feed.matched(x, y)
        self.assertEqual(p["es"][0], feed.BUDGET)
        self.assertEqual(p["amount"], Q(50, 801))
        self.assertEqual(p["cash"] + p["amount"] + p["fee"], 1)
        self.assertEqual(sum(p["v"][0]), sum(p["v"][1]))
        self.assertLess(feed.outcome(p, paths["H"][0])["d"], 0)
        with self.assertRaises(ValueError):
            feed.outcome(p, (None, Q(0)))

    def test_flat(self):
        paths = {k: ((Q(0), Q(0)),) for k in feed.LAWS}
        x = feed.composition((Q(".1"), Q(0)), paths)
        p = feed.matched(x, x)
        self.assertEqual(10 * p["amount"], 1 - p["fee"])
        self.assertEqual(feed.outcome(p, (Q(-1), None))["d"], 0)
        y = feed.composition((Q(0), Q(0)), paths)
        self.assertEqual(feed.matched(x, y)["amount"], 0)
        self.assertEqual(feed.support([0.0, 1e-12, 1.0, 2.0]), 2)


if __name__ == "__main__":
    unittest.main()
