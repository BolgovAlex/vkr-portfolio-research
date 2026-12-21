"""Искусственные примеры общей ликвидности"""
from itertools import combinations_with_replacement, product
from fractions import Fraction as F
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from books import Pool, SIDES, prices, consume, MODES
from ranges import local, extremes, signs


class Shared(unittest.TestCase):
    def test_prefix(self):
        for side, d in SIDES.items():
            p = Pool("X", side, F(100), F(100+d), dict(H=3, B=1, M=3))
            row = prices(p, "10", "FREE_CAP", 2, 1)
            f = consume(p, "10", row)
            self.assertEqual(row, [100, 100+d*F(1,10)])
            self.assertEqual(f["H"], f["M"])
            self.assertEqual(f["B"]["gross_usd"], 100)
            self.assertEqual((f["H"]["filled"], f["H"]["walk_usd"]), (2, F(1,10)))
            self.assertEqual(f["H"]["gross_usd"], 200+d*F(1,10))
            self.assertEqual(f["H"]["fee_usd"], F(6000+3*d, 100000))
            with self.assertRaises(ValueError):
                consume(p, "10", row[::-1])
            with self.assertRaises(ValueError):
                consume(p, "10", [100+d*F(11,100)])
            with self.assertRaises(ValueError):
                prices(p, "10", "FULL_CAP", 2, 1)
            for item in consume(p, "10", []).values():
                self.assertEqual([item[k] for k in ("filled", "walk_usd", "gross_usd", "fee_usd")], [0]*4)

    def test_flat_and_tie(self):
        p = Pool("X", "SELL", F(100), F(100), dict(M=2, H=1, B=1))
        self.assertEqual(prices(p, "LIMIT", "FULL_CAP", 2, 1), [100, 100])
        parts = [local(p, "LIMIT", "FREE_CAP", "B", "H", F(200), F(200))]
        self.assertEqual(extremes(parts), ([(0, 0, 0)], [(0, 0, 0)]))

    def test_extrema(self):
        for (side,d), mode, qx, qy in product(SIDES.items(), MODES, range(4), range(4)):
            p = Pool("X", side, F(100), F(100+d), dict(B=qx,H=qy,M=3))
            low, high = extremes([local(p, "LIMIT", mode, "B", "H", 500, 300)])
            outcomes = []
            for k in (range(4) if mode == "FREE_CAP" else [3]):
                for u in combinations_with_replacement([0,F(1,4),F(2,3),1], k):
                    f = consume(p, "LIMIT", [p.C+d*v for v in u])
                    def total(m):
                        return f[m]["fee_usd"]+f[m]["walk_usd"]
                    outcomes.append(10000*(total("H")/300-total("B")/500))
            self.assertEqual((low[0][0], high[0][0]), (min(outcomes), max(outcomes)))

    def test_touch(self):
        self.assertEqual(signs(2,0,3,"x"), dict(x_strict=0,x_touch=1,x_opposite=0,x_contains_zero=1))
        self.assertEqual(signs(-1,-2,1,"x"), dict(x_strict=0,x_touch=0,x_opposite=1,x_contains_zero=1))
        self.assertEqual(signs(0,0,0,"x"), dict(x_strict=0,x_touch=1,x_opposite=0,x_contains_zero=1))


if __name__ == "__main__":
    unittest.main()
