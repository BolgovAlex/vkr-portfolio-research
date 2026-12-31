"""Авторские пробы целого шага, обязательного выхода и неполной цены"""

import sys
import unittest
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r138.results.sol_4.api import orders, prepare, round_package
from r138.results.sol_4.example import example_input
from r138.results.sol_4.metrics import affine_complement


class OrdersTest(unittest.TestCase):
    def test_one_extra_share_creates_exact_cash_shortage(self):
        u = example_input()
        naive = orders(u, "naive")
        safe = orders(u, "safe")
        self.assertEqual(naive, {
            "before": (100, 100), "target": (150, 0), "delta": (50, -100),
            "funded": False, "capped": True,
        })
        self.assertEqual(safe, {
            "before": (100, 100), "target": (149, 0), "delta": (49, -100),
            "funded": True, "capped": True,
        })
        detailed = round_package(prepare(u), "naive")
        self.assertEqual(detailed.free, Fraction("-0.010005"))
        self.assertEqual(detailed.forced_sale_mark, Fraction("96499.009505"))
        self.assertEqual(detailed.nav, detailed.free + detailed.pending + detailed.stock)

    def test_missing_price_required_for_zero_target_sale(self):
        u = example_input()
        for variant in ("naive", "safe"):
            with self.subTest(variant=variant):
                self.assertIsNone(orders(u | {"prices": (Fraction(10), None)}, variant))
                extended = {k: (*u[k], Fraction(0)) for k in ("c", "w", "v")}
                extended["prices"] = (*u["prices"], None)
                self.assertEqual(orders(u | extended, variant)["delta"][-1], 0)

    def test_exact_touch_of_both_caps_is_feasible(self):
        # Восемь позиций стоимостью 10 000 каждая, оборот нулевой
        u = dict(c=("0.1",) * 8, e=0, w=("0.1",) * 8, v=("0.1",) * 8, prices=(Fraction(100),) * 8)
        result = orders(u, "naive")
        self.assertTrue(result["capped"])
        self.assertEqual(result["delta"], (0,) * 8)

    def test_pair_of_means_cannot_reveal_single_departure_from_known_level(self):
        on_line = [(Fraction(n), Fraction(2 * n + 1)) for n in range(1, 7)]
        self.assertTrue(affine_complement(on_line + [(Fraction(8), Fraction(13))]))
        self.assertFalse(affine_complement(on_line))


if __name__ == "__main__":
    unittest.main()
