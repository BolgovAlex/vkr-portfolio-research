from pathlib import Path
import sys, unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint


class TestJoint(unittest.TestCase):
    def test_require_both(self):
        positive = dict(mean=joint.feed.DELTA, low=0.00001)
        self.assertTrue(joint.benefit(dict(B_H=positive, B_U=positive)))
        self.assertFalse(joint.benefit(dict(B_H=positive, B_U=dict(positive, low=0))))
        self.assertFalse(
            joint.benefit(dict(B_H=dict(positive, mean=0.0001), B_U=positive))
        )

    def test_sign(self):
        g = dict(B_H=dict(mean=0.01), B_U=dict(mean=-0.01), H_U=dict(mean=-0.02))
        upper = dict(mean=0.08, gap_H=0.10, gap_B=0.09)
        joint.links(g, upper)
        with self.assertRaises(ValueError):
            joint.links(g, dict(upper, gap_H=0.09, gap_B=0.10))


if __name__ == "__main__":
    unittest.main()
