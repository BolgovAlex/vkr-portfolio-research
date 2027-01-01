"""Совместная опора и фактический отказ от второй заявки"""

from pathlib import Path
import sys
import unittest
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint
from r164.results.sol_4 import demo


class TestJoint(unittest.TestCase):
    def test_isolated_difference(self):
        matrix = np.random.default_rng(42).standard_normal((6, 270))
        self.assertTrue(joint.supported(matrix))
        matrix[-1] = matrix[0]
        matrix[-1, :4] += 1
        self.assertFalse(joint.supported(matrix))

    def test_boundary(self):
        sale = demo.plan().sales
        allowed = demo.simulate(sale, True, 10)
        higher = demo.simulate(sale, True, 11)
        delayed = demo.simulate(sale, False, 10)
        self.assertTrue(any(allowed["second"]))
        self.assertEqual(higher["status"], "STOP")
        self.assertEqual(delayed["status"], "WAIT")
        for r in (higher, delayed):
            self.assertEqual(r["first"], allowed["first"])
            self.assertFalse(any(r["second"]))
        self.assertEqual(delayed["cash"] + delayed["pending"], higher["cash"])


if __name__ == "__main__":
    unittest.main()
