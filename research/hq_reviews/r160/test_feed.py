"""Границы общего набора TEST, без расчета оптимумов"""

import unittest
import sys
from pathlib import Path
from dataclasses import replace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r160 import feed as f


class Input(unittest.TestCase):
    def test_budget(self):
        for s in f.cases():
            self.assertEqual(s.nav, 10_000 * f.USD)
            self.assertEqual(s.limits, (2,) * 9)
        early, late = f.cases()[1:3]
        self.assertEqual(
            replace(early, cash=late.cash, pending=late.pending, name=late.name), late
        )
        self.assertLess(late.cash, early.cash)
        with self.assertRaisesRegex(ValueError, "размер"):
            f.validate(replace(early, cash=100_000 * f.USD))
        with self.assertRaises(ValueError):
            f.validate(replace(early, price=(True,) * 9))

    def test_money(self):
        s = f.cases()[1]
        q = (1, 2, 2, 2, 2, 1, 1, 1, 0)
        p = f.order(s, q)
        self.assertEqual(p.debit, 48500 * 1001 * 1001 * 10)
        self.assertEqual(p.credit, 46000 * 999 * 999 * 10)
        self.assertEqual(p.free + p.stock + s.rights + s.pending + p.credit, p.nav)
        self.assertEqual(p.nav, s.nav - p.fee - p.slip)
        self.assertEqual(f.fills(p, "short_sale"), (f.ZERO, f.ZERO))
        self.assertEqual(f.fills(p, "short_buy"), (p.sell, f.ZERO))
        self.assertEqual(len(f.wealth(s, p, "H")), 12)
        cash = f.cases()[0]
        self.assertEqual(f.wealth(cash, f.order(cash, f.ZERO), "B"), (cash.nav,) * 12)

    def test_cap(self):
        s = f.cases()[4]
        q = (2, 0, 0, 0, 0, 0, 0, 0, 0)
        p = f.order(s, q)
        self.assertEqual(10 * p.largest, s.nav)
        self.assertGreater(10 * p.largest, p.nav)
        self.assertFalse(p.ok)
        self.assertIsNone(f.fills(p, "short_buy"))
        self.assertTrue(f.order(s, f.ZERO).ok)


if __name__ == "__main__":
    unittest.main()
