import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint


class TestScope(unittest.TestCase):
    def test_intersection(self):
        self.assertEqual(
            joint.upper(joint.join([True] * 5, [True] * 3 + [False] * 2)), 50
        )
        with self.assertRaises(ValueError):
            joint.upper([True, False, True, False, False])

    def test_asymmetric_rejection(self):
        sym = [True] * 3 + [False] * 2
        box = [True] * 2 + [False] * 3
        a = dict(sym=sym, box=box)
        d = dict(sym=sym, late=box)
        p = dict(base=sym, low=sym)
        self.assertEqual(
            joint.conditions(a, d, p, dict(extra=[0, 0, 1, 1, 0]))["box"], 25
        )
        with self.assertRaises(ValueError):
            joint.conditions(a, d, p, dict(extra=[0] * 5))


if __name__ == "__main__":
    unittest.main()
