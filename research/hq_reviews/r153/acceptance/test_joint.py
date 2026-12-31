from pathlib import Path
import sys, unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint


class TestJoint(unittest.TestCase):
    def test_calendar(self):
        l = dict(n=2, mean=-0.03)
        g = dict(mean=0.015, correction=0.02, cost=-0.005, simple=0.0)
        joint.relation(l, g, g, 3)
        with self.assertRaises(ValueError):
            joint.relation(l, g, g, 2)

    def test_criteria(self):
        g = dict(low=-joint.feed.DELTA, mean=0.01)
        self.assertFalse(joint.verdict(dict(high=-0.01), g)["both"])
        g["low"] = 0.001
        self.assertFalse(joint.verdict(dict(high=0), g)["both"])
        self.assertTrue(joint.verdict(dict(high=-0.01), g)["both"])


if __name__ == "__main__":
    unittest.main()
