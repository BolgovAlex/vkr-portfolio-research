"""Синтетические проверки закона, комиссии и границ календаря"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r168 import feed


class Checks(unittest.TestCase):
    def test_mix(self):
        law = feed.laws([-0.1, -0.1], [0.1, 0.1])
        self.assertEqual(law["MIX"], (-0.1, -0.1, 0.1, 0.1))
        self.assertAlmostEqual(feed.crps(law["MIX"], 0), 0.05)
        self.assertEqual(feed.crps([0], 0), 0)
        self.assertRaises(ValueError, feed.laws, [0.1], [0.2, 0.3])

    def test_fee_and_score(self):
        self.assertAlmostEqual(feed.change([0.1], [0.12], 0.0003), 0.0117)
        self.assertAlmostEqual(feed.change([], [], 0.0003), -0.0003)
        v = [0.2, -0.01, -0.01, 0.07]
        self.assertAlmostEqual(
            feed.crps([x - 0.001 for x in v], 0.019), feed.crps(v, 0.02)
        )

    def test_unknown(self):
        self.assertRaises(ValueError, feed.change, [0], [None], 0)
        self.assertRaises(ValueError, feed.change, [0.01], [float("inf")], 0)
        self.assertRaises(ValueError, feed.laws, [], [])

    def test_denominator(self):
        v = [0.02 if i % 4 else None for i in range(270)]
        out = feed.interval(v)
        self.assertEqual(out["n"], 202)
        for k in ("mean", "low", "high"):
            self.assertAlmostEqual(out[k], 0.02)


if __name__ == "__main__":
    unittest.main()
