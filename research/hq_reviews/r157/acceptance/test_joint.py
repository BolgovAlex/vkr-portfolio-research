from pathlib import Path
import sys, unittest
from fractions import Fraction as Q

sys.path.insert(0, str(Path(__file__).resolve().parent))
from joint import book, feed


class TestJoint(unittest.TestCase):
    def row(self, history):
        raw = feed.base.origin(history, 60)
        return feed.extend(feed.sizing.decisions((raw,))[0], history)

    def test_midyear(self):
        # Одинаковые конечные множители полугодий, внутри каждого есть просадка
        row = self.row((Q(2), Q(1, 2), Q(1), Q(1), Q(1), Q(3, 2)) * 10)
        self.assertEqual(row["z_r"], 1)
        self.assertTrue(row["cut_d"])
        path = (Q(1), Q(2)) + (Q(1),) * 11
        combined = book([row], [path])
        self.assertEqual(combined["sol_2"]["end_r"], 0)
        self.assertEqual(combined["sol_2"]["dd_r"], 1)
        self.assertEqual(combined["sol_2"]["prevented"], 1)
        self.assertEqual(combined["sol_3"]["changed"], 1)

    def test_boundary(self):
        row = self.row((Q(9, 8),) * 60)
        at = (Q(1), Q(3, 4)) + (Q(1),) * 11
        self.assertEqual(book([row], [at])["sol_2"]["dd_r"], 0)
        with self.assertRaises(ValueError):
            book([row], [at[:-1]])


if __name__ == "__main__":
    unittest.main()
