"""Проверки общего календаря до выдачи заданий"""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r176 import feed


class TestFeed(unittest.TestCase):
    def test_prefix(self):
        for k in range(81):
            snap = feed.first(k)
            self.assertEqual(set(snap), {"format", "month", "prices", "state"})
            self.assertEqual(snap["state"], feed.old.before_buys(k, False))
            self.assertEqual(
                feed.nav(snap["state"], snap["prices"]),
                (100000000000 - (240 + k) * 100000),
            )

    def test_m(self):
        rows = [feed.before_m(*key) for key in feed.PRIMARY]
        self.assertEqual([feed.submit(s, m) for s, p, m in rows], [79, 78, 79, 38])
        self.assertEqual(
            feed.report(rows[0][2], 25), dict(id="buy_M", name="M", qty=25, price=10000)
        )

    def test_contract(self):
        self.assertEqual(len(list(feed.cases())), 648)
        for k in (-1, 81, True):
            with self.assertRaises(ValueError):
                feed.first(k)
        with self.assertRaises(ValueError):
            feed.buys(-1)


if __name__ == "__main__":
    unittest.main()
