"""Открытые тесты календаря без данных рынка"""

from pathlib import Path
import unittest, sys
from math import gcd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r218 import feed as f


class Tests(unittest.TestCase):
    def test_equal(self):
        for name, (n, copies) in f.SCHEMES.items():
            a = f.design(name)
            f.validate(name, a)
            self.assertEqual(
                sum(sum(i * i for i in s) for s in a),
                copies * sum(i * i for i in range(259)),
            )
            self.assertEqual(f.SIZE * n, 259 * copies)
        self.assertEqual(259 // gcd(f.SIZE, 259), 37)

    def test_repeat(self):
        rows = f.design("EVEN")
        with self.assertRaisesRegex(ValueError, "повтор"):
            f.validate("EVEN", rows[:-1] + rows[:1])

    def test_overlap(self):
        rows = f.design("EVEN")
        with self.assertRaisesRegex(ValueError, "пересечение"):
            f.validate("EVEN", ((0, 11, *rows[0][2:]),) + rows[1:])

    def test_unbalanced(self):
        rows = f.design("RUN")
        with self.assertRaisesRegex(ValueError, "кратность"):
            f.validate("RUN", (f.design("EVEN")[0],) + rows[1:])


if __name__ == "__main__":
    unittest.main()
