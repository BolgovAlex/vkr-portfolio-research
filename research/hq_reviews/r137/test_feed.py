import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r137 import feed as f


class Allocation(unittest.TestCase):
    def test_cashless(self):
        c = (0.08, 0.0)
        plans = f.construct(c, 0.92, (0.08, 0.08), "delayed")
        self.assertAlmostEqual(plans["radial"]["F"], 0.0)
        self.assertAlmostEqual(plans["retain"]["F"], 0.08)
        self.assertAlmostEqual(plans["matched"]["F"], 0.0)
        free = f.construct(c, 0.92, (0.08, 0.08), "available")
        self.assertAlmostEqual(free["retain"]["F"], 0.16)

    def test_no_trades(self):
        p = f.construct((), 0.7, (), "delayed")["retain"]
        self.assertEqual(p["B"], 0)
        self.assertAlmostEqual(p["A"], 1 - 0.7 * f.SELL)
        self.assertAlmostEqual(p["S"], 0.7)

    def test_move(self):
        c = (0.08, 0.0)
        p = f.construct(c, 0.90, (0.08, 0.08), "delayed")
        cap = 0.02 / (1 + f.BUY)
        self.assertAlmostEqual(p["retain"]["F"], 0.08 + cap)
        self.assertAlmostEqual(p["radial"]["F"], 2 * cap)
        self.assertAlmostEqual(p["matched"]["F"], p["radial"]["F"])
        self.assertLess(p["matched"]["turn"], p["radial"]["turn"])

    def test_caps(self):
        p = f.construct((0.0,) * 8, 0.0, (0.1,) * 8, "available")
        for plan in p.values():
            self.assertAlmostEqual(plan["F"], 0.8 * plan["A"])

    def test_bad(self):
        with self.assertRaises(ValueError):
            f.construct((0.5,), 0.51, (0.08,), "delayed")


if __name__ == "__main__":
    unittest.main()
