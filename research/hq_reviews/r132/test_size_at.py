"""Общие пробы номинального среза для Sol 3 и Sol 4"""

import sys
import unittest
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r132 import feed
from r131.results.sol_4.test_size import frames


class Size(unittest.TestCase):
    def test_price(self):
        j, s, f = frames()
        for bp in feed.BPS:
            p = feed.size_at(j, s, (0.1, 0.05), 100, f, bp)
            self.assertEqual(p["quantities"], {"A": int(bp == 0), "B": None, "C": 0})
            self.assertEqual(p["unpriced"], Fraction(1, 20))
            self.assertEqual(p["whole"] + p["rounding"], Fraction(1, 10))

    def test_fee_and_reserve(self):
        j, s, f = frames()
        p = feed.size_at(j, s, (0.1, 0.05), 200, f, 100)
        self.assertEqual(p["quantities"]["A"], 1)
        self.assertEqual(p["whole"], Fraction(101, 2000))
        self.assertEqual(p["buy_fee"], p["whole"] * Fraction(3, 10000))
        self.assertEqual(p["reserve"] + p["buy_fee"] + p["whole"] + p["unpriced"], 1)


if __name__ == "__main__":
    unittest.main()
