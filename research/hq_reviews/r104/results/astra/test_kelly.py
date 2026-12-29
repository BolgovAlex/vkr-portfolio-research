"""Внешний вызов и точная проверка кандидата на произвольных учебных ценах"""

from fractions import Fraction as Q
import importlib.util
from itertools import product
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from kelly import target


def independent_import(name, source):
    spec = importlib.util.spec_from_file_location(name, source)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class InterfaceTests(unittest.TestCase):
    def test_import_and_no_mutation(self):
        path = sys.path[:]
        try:
            sys.path[:] = []
            api = independent_import("external_astra", HERE / "kelly.py")
            args = (100_170_000_000, (1000, 0), "NU", (1017, 2029))
            self.assertEqual(api.target(*args), (984, 493))
            self.assertEqual(api.target(*args), (984, 493))
            self.assertEqual(args, (100_170_000_000, (1000, 0), "NU", (1017, 2029)))
        finally:
            sys.path[:] = path

    def test_unknown(self):
        valid = [10**11, (1, 0), "UD", (1017, 2029)]
        for idx in range(4):
            args = valid.copy()
            args[idx] = None
            with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
                target(*args)
        for idx in (1, 3):
            for bad in ((None, 1), (1, None)):
                args = valid.copy()
                args[idx] = bad
                with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
                    target(*args)

    def test_shape_sign_type_and_value(self):
        invalid = ((0, -1, True, 1.0, "1000", 10_169_999),
                   ([1, 0], (-1, 0), (False, 1), (1, 1.0), (1,), (1, 1, 1)),
                   ("NUU", "x", "UU ", "Nu", "UX", ("U", "D"), 1),
                   ([1, 1], (0, 1), (1, -3), (True, 1), (1, 0.1), (1,), (1, 2, 3)))
        for idx, cases in enumerate(invalid):
            for bad in cases:
                args = [10**11, (1, 0), "UD", (1017, 2029)]
                args[idx] = bad
                with self.assertRaisesRegex(ValueError, "^STOP"):
                    target(*args)

    def test_exact_cap_and_first_lot(self):
        prices = (137, 3571)
        for i, price in enumerate(prices):
            old = (7, 0) if not i else (0, 7)
            ceiling = 10 * price * 10000 * 7
            for delta, expected in ((-1, 6), (0, 7), (1, 7), (ceiling, 7)):
                self.assertEqual(target(ceiling + delta, old, "NN", prices)[i], expected)
            one = 10 * price * 10000
            self.assertEqual(target(one - 1, (0, 0), "UU", prices)[i], 0)
            self.assertEqual(target(one, (0, 0), "UU", prices)[i], 1)
        self.assertEqual(target(1, (0, 0), "UU", (1, 1)), (0, 0))
        self.assertEqual(target(10**36 - 1, (0, 0), "UU", (1, 2)), (10**31 - 1, 5*10**30 - 1))
        self.assertEqual(target(100_000, (10, 0), "NN", (1, 2000)), (1, 0))

    def test_claim_can_reach_neutral_ceiling(self):
        # Между отметками 10 и 10,17 из таблицы расположен вымышленный граничный пример
        nav, marks, old = 100_040_000_000, (1004, 2000), (1000, 0)
        self.assertEqual(target(nav, old, "ND", marks), (996, 0))
        self.assertEqual(target(nav + 359_999_999, old, "ND", marks), (999, 0))
        self.assertEqual(target(nav + 360_000_000, old, "ND", marks), old)
        self.assertEqual(target(nav + 422_880_000, old, "ND", marks), old)

    def test_r103_at_fixed_prices(self):
        previous = HERE.parents[2] / "r103/results/astra/kelly.py"
        prior = independent_import("prior_astra", previous)
        for a, b in product("UND", repeat=2):
            for old in ((0, 0), (1000, 500), (1, 499), (999, 501), (1001, 0), (0, 5000)):
                self.assertEqual(target(10**11, old, a+b, (1000, 2000)),
                                 prior.target(10**11, old, a+b))

    def test_four_outcomes_and_price_scaling(self):
        prior = independent_import("astra_fraction", HERE.parents[2] / "r103/results/astra/kelly.py")
        for prices in ((1, 37), (1017, 2029), (1119, 1871), (10**12, 81)):
            for pair in product("UND", repeat=2):
                for old in ((0, 0), (10, 20), (3, 0), (0, 1)):
                    nav = 1_000_003 + sum(n * m * 10000 for n, m in zip(old, prices))
                    qty = target(nav, old, "".join(pair), prices)
                    self.assertIs(type(qty), tuple)
                    self.assertTrue(all(type(v) is int for v in qty))
                    self.assertEqual(qty, target(nav*13, old, "".join(pair),
                                                 tuple(m*13 for m in prices)))
                    # Равные прежние доли в задаче R103 при вспомогательном масштабе
                    norm = (old[0]*prices[0]*2, old[1]*prices[1])
                    proof = prior.certificate(nav*2000, norm, "".join(pair))
                    self.assertTrue(proof["valid"])
                    for i, x in enumerate(proof["x"]):
                        unit = 10000 * prices[i]
                        self.assertLessEqual(Q(qty[i] * unit, nav), x)
                        self.assertLess(x, Q((qty[i] + 1) * unit, nav))
