import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint


class TestJoint(unittest.TestCase):
    def test_tail_switch(self):
        x = [0.4, 0] + [0] * 18
        y = [0, 0.3] + [0] * 18
        r = joint.bounds(x, y)
        self.assertAlmostEqual(r["own"], 0.1)
        self.assertAlmostEqual(r["paired"], -0.3)
        self.assertAlmostEqual(r["reverse"], 0.4)

    def test_tied_and_strict(self):
        x = [0.26] + [0.25] * 24
        r = joint.risk(x)
        self.assertEqual((r["var"], r["above"]), (0.25, 1))
        self.assertAlmostEqual(r["es"], 0.258)
        self.assertAlmostEqual(joint.bounds(x, x)["overlap"], 1.0)
        self.assertEqual(joint.clusters(x)["disjoint"], 1)


if __name__ == "__main__":
    unittest.main()
