"""Точное касание, субцентовый дефицит и неизвестная цена"""

from fractions import Fraction as F
import unittest

from api import BUY, SELL, V, _settlement, cash
from run import _block_safe, _usd_mean


class CashTests(unittest.TestCase):
    def at_boundary(self, old_fraction):
        old = 200 + old_fraction
        cost_room = (1 + BUY) * (10 - old_fraction)
        e = 1 - (old + cost_room) / V
        return dict(c=(old / V,), e=e, w=(F(1, 20),), v=(F(210, V),), prices=(F(10),))

    def test_exact_funding_boundary_and_one_cent_of_initial_value(self):
        edge = self.at_boundary(F(0))
        for variant in ("naive", "safe"):
            z = cash(edge, variant)
            self.assertEqual(z["opening"], F("10.02001"))
            self.assertEqual(z["paid"], z["opening"])
            self.assertEqual(z["free"], F(0))
            self.assertEqual(z["pending"], edge["e"] * V * (1 - SELL))
            self.assertTrue(z["funded"])
            self.assertTrue(all(isinstance(value, F) for value in tuple(z.values())[:-1]))

        short = self.at_boundary(F(1, 100))
        naive, safe = (cash(short, name) for name in ("naive", "safe"))
        self.assertEqual(naive["free"], -F("0.00002001"))
        self.assertFalse(naive["funded"])
        self.assertEqual(safe["paid"], F(0))
        self.assertEqual(safe["stock"], F(200))
        self.assertEqual(safe["free"], F("10.01998999"))
        self.assertTrue(safe["funded"])
        self.assertEqual(_settlement(short, "safe").rounding_release, F(1, 100))

    def test_missing_price_and_separate_forced_sale(self):
        u = dict(c=(0,), e=F(1, 2), w=(F(1, 20),), v=(0,), prices=(None,))
        for variant in ("naive", "safe"):
            self.assertIsNone(cash(u, variant))
            empty = dict(u, w=(0,))
            z = _settlement(empty, variant)
            self.assertFalse(z.share_trade)
            self.assertEqual(z.balance["paid"], F(0))
            self.assertEqual(z.balance["pending"], F(V, 2) * (1 - SELL))
            self.assertEqual(z.balance["pending"], z.forced_pending)


class DisclosureTests(unittest.TestCase):
    def test_constant_offset_and_sparse_paired_difference(self):
        full = [F(V)] * 6 + [F(V) - F(1, 100)]
        self.assertIsNone(_usd_mean(full))
        self.assertFalse(_block_safe({"nav": full}))
        dense = [F(V) - F(i, 100) for i in range(1, 8)]
        alternative = dense[:-1] + [dense[-1] - F(1, 100)]
        self.assertEqual(_usd_mean(dense), "99999.96")
        self.assertFalse(_block_safe({"safe": dense, "naive": alternative}))


if __name__ == "__main__":
    unittest.main()
