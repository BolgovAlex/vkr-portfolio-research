import sys
import unittest
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).parent.resolve()))
import joint


class TestJoint(unittest.TestCase):
    def test_orders(self):
        r = dict(
            fee_bps=-1,
            total_bps=9,
            q_first_bps=4,
            r_second_bps=6,
            r_first_bps=8,
            q_second_bps=2,
            equity_share_bps=3,
            selection_bps=7,
        )
        self.assertEqual(joint.choose(r), dict(first="ranking", same_order=True))
        self.assertFalse(
            joint.choose(r | dict(q_first_bps=8, r_second_bps=2))["same_order"]
        )
        with self.assertRaises(ValueError):
            joint.choose(r | dict(fee_bps=0))

    def test_amounts(self):
        v = joint.amounts(
            {k: dict(x=(0.1, 0.05, 0), c=(0.01, 0.07, 0)) for k in ("H", "B")}
        )
        np.testing.assert_allclose(v["B"], [0.09, 0, 0])

    def test_skipped(self):
        self.assertIsNone(joint.score(np.zeros(2), np.ones(2), [0, 0]))
        self.assertAlmostEqual(
            joint.score(np.zeros(2), np.array([0.5, 0.4]), [1, 0]), 0.25
        )

    def test_blocks(self):
        self.assertEqual(
            joint.interval([np.nan, -0.125] * 9, count=30), [-0.125, -0.125]
        )
        with self.assertRaises(ValueError):
            joint.interval([np.nan] * 6, count=30)


if __name__ == "__main__":
    unittest.main()
