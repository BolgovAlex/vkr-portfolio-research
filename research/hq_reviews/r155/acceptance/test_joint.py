from fractions import Fraction as Q
from pathlib import Path
import sys, unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint


class TestJoint(unittest.TestCase):
    def test_strict_limit(self):
        joint.consistent(2, Q(1, 4))
        joint.consistent(3, Q(1, 4) + Q(1, 10**40))
        with self.assertRaises(ValueError):
            joint.consistent(3, Q(1, 4))

    def test_cash(self):
        q = Q(5, 16)
        joint.consistent(3, q)
        joint.consistent(2, (1 - Q(20, 100)) * q)
        with self.assertRaises(ValueError):
            joint.consistent(2, (1 - Q(10, 100)) * q)


if __name__ == "__main__":
    unittest.main()
