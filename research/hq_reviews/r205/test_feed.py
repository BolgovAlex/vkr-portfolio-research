"""Проверка штаба до передачи ведомостей"""

import unittest
from unittest.mock import patch
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r205 import feed as f, prepare


class Input(unittest.TestCase):
    def test_fee_tick(self):
        for side, old, last in ((1, 10500, 10096), (-1, 9500, 9903)):
            order = dict(sent=side, m=10000, limit=old)
            self.assertEqual(f.boundary(order, 100), last)
            self.assertLessEqual(f.rate(order, last), 100)
            self.assertGreater(f.rate(order, last + side), 100)
        self.assertIsNone(f.boundary(dict(sent=1, m=1, limit=1), 0))
        self.assertEqual(f.boundary(dict(sent=-1, m=1, limit=1), 0), 2)
        with self.assertRaises(ValueError):
            prepare.cents(10001)

    def test_prefix(self):
        with patch.object(f, "replies", side_effect=AssertionError):
            plans = f.plans()
            self.assertEqual(len(plans), 36)
            self.assertEqual(sum(len(p["orders"]) for p in plans.values()), 431)
            for p in plans.values():
                self.assertFalse({"execution", "fills", "marks", "end"} & set(p))
                self.assertEqual(
                    sum(f.reserve(o, o["limit"]) for o in p["orders"].values()),
                    p["reserve"],
                )
                self.assertTrue(
                    all(set(o) == {"sent", "m", "limit"} for o in p["orders"].values())
                )

    def test_rejection(self):
        cases = list(f.cases())
        rejects = [o for c in cases for o in f.lines(c) if not o["q"]]
        self.assertEqual(len(rejects), 22)
        self.assertTrue(all(o["price"] is None and not o["fee"] for o in rejects))
        p = f.plans()[cases[0]["id"]]
        r = f.replies()[p["id"]]
        with self.assertRaises(ValueError):
            f.combine(p, dict(r, execution=p["signal"]))
        r["fills"].popitem()
        with self.assertRaises(ValueError):
            f.combine(p, r)


if __name__ == "__main__":
    unittest.main()
