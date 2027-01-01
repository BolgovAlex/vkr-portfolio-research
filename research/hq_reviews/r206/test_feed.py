"""Критические границы подготовки, без оптимизации по ответам"""

from pathlib import Path
import sys, unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r206 import feed as f, prepare


class Signal(unittest.TestCase):
    def test_limit(self):
        for s in (10, -10):
            o = dict(sent=s, m=10000, limit=10500 if s > 0 else 9500)
            p = 10096 if s > 0 else 9903
            row = dict(o, q=s // 2, price=p, fee=5 * p * 3)
            item = f.item(row)
            self.assertEqual(item, dict(u=f.cost(o, p) * 10, v=500000000))
            self.assertEqual(f.cap(o, item["u"]), p)
            self.assertTrue(f.compatible(row, p))
            self.assertFalse(f.compatible(row, f.cap(o, item["u"] - 1)))
        self.assertIsNone(f.cap(dict(sent=1, m=1, limit=1), 0))
        self.assertIsNone(f.item(dict(sent=1, q=0, price=None, fee=0)))
        self.assertEqual(
            f.item(dict(sent=1, q=1, m=1000, limit=1000, price=990, fee=2970))["u"], 0
        )

    def test_signal(self):
        with patch.object(prepare.old, "replies", side_effect=AssertionError):
            ps = prepare.before()
        self.assertEqual(ps, f.plans())
        self.assertEqual(ps["B/2020-06-30"]["common_bp"], 29)
        self.assertEqual(ps["B/2020-06-30"]["budget"], 274769419)
        self.assertEqual(sum(len(p["orders"]) for p in ps.values()), 431)

    def test_money(self):
        for p in f.plans().values():
            saved = sum(f.reserve(o, o["limit"]) for o in p["orders"].values())
            self.assertEqual(saved, p["reserve"])
            for o in p["orders"].values():
                risk = f.risk(o, o["common"])
                limit = f.cap(o, risk)
                self.assertLessEqual(f.risk(o, limit), risk)
                self.assertLessEqual(f.reserve(o, limit), f.reserve(o, o["limit"]))


if __name__ == "__main__":
    unittest.main()
