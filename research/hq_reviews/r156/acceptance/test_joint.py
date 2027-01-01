from pathlib import Path
import sys, unittest
from fractions import Fraction as Q

sys.path.insert(0, str(Path(__file__).resolve().parent))
from joint import book, feed


class TestJoint(unittest.TestCase):
    def row(self):
        a = (7,) * 3 + (13,) * 46
        return feed.size(dict(t=60, x=a, y=a, den=100, q_ind=Q(9, 100)), Q(51, 100))

    def test_rounding_and_outcome(self):
        row = self.row()
        down = book([row], [Q(1, 2)])
        self.assertEqual(down["sol_2"]["prevented"], 1)
        self.assertEqual(down["sol_3"]["ceil_over"], 1)
        self.assertEqual(down["sol_4"]["10"]["risk"], 1)
        up = book([row], [Q(-1, 5)])
        self.assertEqual(up["sol_2"]["worse"], 1)
        self.assertEqual(up["sol_1"], down["sol_1"])

    def test_zero_and_contact(self):
        row = feed.size(
            dict(t=60, x=(3,) * 3 + (5,) * 46, y=(4,) * 49, den=16, q_ind=Q(1, 4)),
            Q(1, 4),
        )
        self.assertEqual(row["z_r"], 1)
        self.assertEqual(book([row], [Q(1, 4)])["sol_2"]["over_i"], 0)
        flat = feed.size(dict(t=60, x=(1,) * 49, y=(1,) * 49, den=1, q_ind=Q(0)), Q(0))
        self.assertEqual(book([flat], [Q(2, 5)])["astra"]["zero"], 1)
        with self.assertRaises(ValueError):
            book([row], [])


if __name__ == "__main__":
    unittest.main()
