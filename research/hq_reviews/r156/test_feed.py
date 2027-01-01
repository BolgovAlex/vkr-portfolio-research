from pathlib import Path
from fractions import Fraction as Q
import sys, unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r156 import feed as f


class Cases(unittest.TestCase):
    def test_limit(self):
        self.assertEqual(f.cap(Q(-1)), 1)
        self.assertEqual(f.cap(Q(1, 4)), 1)
        self.assertEqual(f.cap(Q(1, 2)), Q(1, 2))

    def test_boundary(self):
        self.assertEqual(f.optimum((0, 0), 3), (0, 0))
        self.assertEqual(f.optimum((-2, 1), 3), (0, 0))
        self.assertEqual(f.optimum((1, 2), 3), (1, 1))

    def test_contact(self):
        self.assertEqual(f.optimum((2, -1), 2), (Q(1, 2), Q(1, 2)))
        self.assertEqual(f.sign_at((2, -1), 2, Q(1, 2)), 0)
        self.assertEqual(f.sign_at((2, -1), 2, Q(1, 2) - Q(1, 10**35)), 1)
        self.assertEqual(f.sign_at((2, -1), 2, Q(1, 2) + Q(1, 10**35)), -1)

    def test_interior(self):
        lo, hi = f.optimum((6, -3), 8)
        self.assertLessEqual(lo, Q(2, 3))
        self.assertGreaterEqual(hi, Q(2, 3))
        self.assertLessEqual(hi - lo, Q(1, 2**f.BITS))

    def test_joint(self):
        # Три плохих полугодия в каждой выборке, остальные благоприятны
        a = (7,) * 3 + (13,) * 46
        sy = dict(x=a, y=a, den=100, q_ind=Q(9, 100))
        plan = f.size(sy, Q(51, 100))
        self.assertTrue(plan["changed"])
        self.assertEqual(plan["z_i"], 1)
        self.assertEqual(plan["z_r"], Q(25, 51))
        with self.assertRaises(ValueError):
            f.size(sy, Q(0))


if __name__ == "__main__":
    unittest.main()
