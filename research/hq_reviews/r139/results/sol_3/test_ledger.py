"""Проверки денежной границы и отдельного требования"""

from fractions import Fraction as F
import unittest

from api import BUY, SELL, V, ledger
from run import Case, lock_cash, rare


class LedgerTests(unittest.TestCase):
    def test_purchase_ceiling_and_frozen_value_transfer(self):
        # На замороженной позиции до 8 000 USD, цена новой акции 1 USD
        opening = F(2000, V)
        frozen_max = F(8000, V)
        e = F(30000, V)
        safe_quantity = opening * V // (1 + BUY)
        self.assertEqual(safe_quantity, 1996)
        state = dict(C=opening, X=frozen_max, e=e, known=(0,), prices=(F(1), None), delta=(safe_quantity, 0))

        z = ledger(state)
        self.assertEqual(z["opening_low"] * V, 2000)
        self.assertEqual(z["free_low"] * V, F("0.006004"))
        self.assertEqual(z["free_high"] - z["free_low"], frozen_max)
        self.assertEqual(z["pending"] * V, F("29940.03"))
        self.assertEqual(z["nav"] * V, F("99936.036004"))
        self.assertEqual(set(z), {"opening_low", "paid", "free_low", "free_high", "pending", "nav"})
        self.assertTrue(all(isinstance(value, F) for value in z.values()))

        known_after = F(61996, V)
        for x in (F(0), frozen_max / 3, frozen_max):
            self.assertEqual(z["free_high"] - x + z["pending"] + known_after + x, z["nav"])

        overdraft = ledger(dict(state, delta=(safe_quantity + 1, 0)))
        self.assertEqual(overdraft["free_low"] * V, -F("0.995997"))
        self.assertGreater(overdraft["free_high"], 0)
        self.assertGreater(overdraft["free_low"] + overdraft["pending"], 0)

    def test_no_buys_and_two_sales_sources_on_a_candidate(self):
        state = dict(C=F("0.2"), X=F(0), e=F("0.1"), known=(0, 1),
                     prices=(F("2.50"), F(25)), delta=(-4, 0))
        z = ledger(state)
        gross_sales = F("0.1001")
        self.assertEqual(z["paid"], 0)
        self.assertEqual(z["free_low"], z["free_high"])
        self.assertEqual(z["pending"], (1 - SELL) * gross_sales)
        self.assertEqual(z["nav"], 1 - SELL * gross_sales)


class DisclosureTests(unittest.TestCase):
    def test_sparse_width_cannot_be_recovered_from_two_means(self):
        rows = []
        for i in range(8):
            x = F("0.02") if i == 7 else F(0)
            s = dict(C=F("0.2") + F(i, 100), X=x, e=F(i + 1, 200),
                     known=(0,), prices=(F(1),), delta=(i + 1,))
            values = ledger(s)
            stock = values["nav"] - values["pending"] - values["free_high"]
            rows.append(Case("old" if x else "new", True, True, True, True,
                             values, stock, s["e"] * (1 - SELL)))
        public = lock_cash(rows)
        self.assertEqual(public["status"], "PARTIAL")
        self.assertIsNotNone(public["mean_free_low_usd"])
        self.assertIsNone(public["mean_free_high_usd"])
        self.assertIsNone(public["mean_nav_usd"])
        self.assertTrue(rare([F(1)] * 7 + [F("0.9999")]))


if __name__ == "__main__":
    unittest.main()
