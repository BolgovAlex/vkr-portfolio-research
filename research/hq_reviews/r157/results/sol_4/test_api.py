from fractions import Fraction
from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r157 import feed
from r157.results.sol_4.api import _allowed, _bad, _maxima, overlap


class OverlapTests(unittest.TestCase):
    def test_bad_triple_does_not_extend(self):
        bad = np.zeros((13, 13), dtype=np.int8)
        bad[0, 0] = bad[1, 2] = bad[2, 3] = 1
        allowed = _allowed(len(bad), feed.HALF)
        self.assertTrue(all(allowed[i, j] for i, j in ((0, 0), (1, 2), (2, 3))))
        self.assertEqual(_maxima(bad, np.ones_like(allowed), allowed), (3, 2, 1))

    def test_exact_price_boundary_with_large_scale(self):
        den = 2**400
        draw = ((2 * den - 1, 2 * den, 2 * den + 1),)
        mask = _bad(draw, den, Fraction(1, 2))
        self.assertEqual(mask.tolist(), [[0, 0, 1]])

    def test_equal_paths_count_by_index_and_equality_is_safe(self):
        monthly = Fraction(3, 4)
        paths, scale = feed.blocks((monthly,) * 60)
        cap = 1 / (4 * (1 - monthly**12))
        row = dict(paths=paths, scale=scale, cap_d=cap, z_r=cap)
        self.assertEqual(
            overlap((row,)),
            dict(any_full=1, disjoint_full=1, ordered_full=1,
                 any_r=0, disjoint_r=0, ordered_r=0),
        )

    def test_two_breaches_pass_three_breach_limit(self):
        # Только первые строки видят спад, вторая выборка целиком плоская
        for crashes, cap, expected in ((2, 1, 0), (3, Fraction(1, 2), 1)):
            history = (Fraction(1, 2),) * crashes + (Fraction(1),) * (60 - crashes)
            paths, scale = feed.blocks(history)
            row = dict(paths=paths, scale=scale, cap_d=cap, z_r=1)
            with self.subTest(crashes=crashes):
                self.assertEqual(tuple(overlap((row,)).values()), (expected,) * 6)


if __name__ == "__main__":
    unittest.main()
