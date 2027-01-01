import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from joint import feed, both, grade

D = feed.DELTA


class Gate(unittest.TestCase):
    def test_strict(self):
        self.assertEqual(grade(dict(mean=0, low=-D, high=D / 2)), "INCONCLUSIVE")
        self.assertEqual(grade(dict(mean=0, low=-D / 2, high=D / 2)), "CLOSE")
        self.assertEqual(grade(dict(mean=D, low=0, high=D * 2)), "INCONCLUSIVE")
        self.assertEqual(grade(dict(mean=D, low=D / 2, high=D * 2)), "ADVANTAGE")

    def test_two(self):
        self.assertEqual(both(["CLOSE", "CLOSE"]), "CLOSE")
        self.assertEqual(both(["CLOSE", "INCONCLUSIVE"]), "INCONCLUSIVE")
        self.assertEqual(both(["ADVANTAGE", grade(None)]), "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
