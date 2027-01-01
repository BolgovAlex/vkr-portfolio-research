from fractions import Fraction as F
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint as j


class Joint(unittest.TestCase):
    def test_log_bracket(self):
        for x, y in ((1, 1), (3, 4), (5, 3)):
            low, high = j.costs(x, y)
            self.assertEqual((low, high), tuple(-a for a in reversed(j.costs(y, x))))
            self.assertLessEqual(high - low, 2)
        with self.assertRaises(ValueError):
            j.costs(0, 100)

    def test_margins_and_risk(self):
        q = list(j.feed.vertices()[0])
        i = next(i for i, v in enumerate(q) if v)
        q[(i + 5) % 15] += q[i]
        q[i] = F(0)
        with self.assertRaisesRegex(ValueError, "margins"):
            j.check_law(q)
        with self.assertRaisesRegex(ValueError, "VaR"):
            j.lower_bound([0] * 15, j.feed.vertices()[0], [1] * 15)

    def test_joint(self):
        joint = j.assemble()
        implied = {
            (r["pair"], r["scope"], r["side"]): F(r["outer_bp_exact"])
            for r in joint["proof"]
        }
        self.assertEqual(len(implied), 20)
        a, b, c = [implied[p, "ALL", "low"] for p in ("B-H", "K-B", "K-H")]
        self.assertGreater(a, 184)
        self.assertGreater(c - a - b, 26)
        q = next(
            r
            for r in joint["witnesses"]
            if r["pair"] == "B-H" and r["scope"] == "VAR_LEFT" and r["side"] == "low"
        )
        self.assertEqual(F(q["violation"]), F(1, 20))
        self.assertGreater(F(q["K-C"]), 0)
        self.assertLess(implied["K-C", "VAR_LEFT", "low"], 0)
        self.assertGreater(implied["K-C", "VAR_LEFT", "high"], 0)


if __name__ == "__main__":
    unittest.main()
