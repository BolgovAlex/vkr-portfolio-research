import sys
from pathlib import Path
from itertools import combinations
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint


class TestJoint(unittest.TestCase):
    def test_limit(self):
        for diff in ((-0.03, 0, 0.06, 0.04), (-0.02, -0.01, -0.04, -0.06)):
            x = [0.01] * 4
            best = max(sum(x) + sum(t) for i in range(3) for t in combinations(diff, i))
            self.assertAlmostEqual(joint.peak_turnover(x, diff, 2), 3 * best)

    def test_tie(self):
        first = dict(base_sign=1, lost=27, reversed=None)
        edge = dict(
            independent_low=-1,
            low=joint.feed.TIE,
            high=0.1,
            independent_high=0.2,
            base=0.03,
        )
        exact = dict(exact_low=0.01, block_low=0.02, block_high=0.03, exact_high=0.04)
        joint.check_range(first, edge, exact)
        with self.assertRaises(ValueError):
            joint.check_range(dict(first, reversed=27), edge, exact)


if __name__ == "__main__":
    unittest.main()
