import sys
import unittest
from fractions import Fraction as Q
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r194 import feed as f


class TestHistory(unittest.TestCase):
    def test_calendar(self):
        accounts = f.books()
        self.assertEqual(sum(j <= 22 for i, j in f.windows()), 253)
        self.assertEqual(sum(j == 23 for i, j in f.windows()), 23)
        self.assertEqual(accounts["H"][-1].nav, Q("393323.5183948352"))
        self.assertEqual(accounts["H"][22].ready, 199)
        self.assertEqual(
            sum(
                f.growth(accounts["H"], i, i + 5) > f.growth(accounts["M"], i, i + 5)
                for i in range(18)
            ),
            12,
        )

    def test_boundaries(self):
        for key, value in (
            ("nav_usd", "0"),
            ("date", "2019-07-31"),
            ("months", "276"),
            ("ready", 198),
        ):
            rows = f.rows(f.FILE)
            rows[23][key] = value
            with self.assertRaises(ValueError):
                f.decode(rows)


if __name__ == "__main__":
    unittest.main()
