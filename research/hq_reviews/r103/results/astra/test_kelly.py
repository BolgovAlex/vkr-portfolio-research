"""Авторские проверки изолированного учебного интерфейса"""

from fractions import Fraction as Q
import importlib.util
from itertools import product
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from kelly import FEE, certificate, target
from lab import NAV, boundaries, cases, universal


class InterfaceTests(unittest.TestCase):
    def test_import_without_path_or_registration(self):
        spec = importlib.util.spec_from_file_location("astra_external", HERE / "kelly.py")
        assert spec is not None and spec.loader is not None
        isolated = importlib.util.module_from_spec(spec)
        path = sys.path[:]
        try:
            sys.path[:] = []
            spec.loader.exec_module(isolated)
            self.assertEqual(isolated.target(NAV, (0, 0), "UD"), (1000, 0))
            self.assertEqual(isolated.target(NAV, (0, 0), "DU"), (0, 500))
        finally:
            sys.path[:] = path

    def test_unknown_and_invalid(self):
        for args in ((None, (0, 0), "NN"), (NAV, None, "UD"), (NAV, (0, None), "NU"),
                     (NAV, (1, 0), None)):
            with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
                target(*args)
        for args in ((0, (0, 0), "NN"), (-1, (0, 0), "UD"), (True, (0, 0), "UU"),
                     (1.0, (0, 0), "NN"), (NAV, (1, False), "DD"), (NAV, [0, 1], "UU"),
                     (NAV, (0, -1), "ND"), (NAV, (1.0, 1), "NN"), (NAV, (1,), "NN"),
                     (NAV, (1, 2, 3), "NN"), (NAV, (10000, 1), "NN"),
                     (NAV, (0, 0), "UX"), (NAV, (0, 0), "U"), (NAV, (0, 0), ("N", "D"))):
            with self.assertRaisesRegex(ValueError, "^STOP"):
                target(*args)

    def test_all_pairs_floor_and_hold(self):
        rows = list(cases())
        self.assertEqual(len(rows), 126)
        self.assertEqual({r["codes"] for r in rows}, {a + b for a, b in product("UND", repeat=2)})
        for r in rows:
            nav, codes = r["nav"], r["codes"]
            assert type(nav) is int and type(codes) is str
            old = (int(r["old_a"]), int(r["old_b"]))
            result = target(nav, old, codes)
            self.assertIs(type(result), tuple)
            self.assertEqual(len(result), 2)
            for i, unit in enumerate((100_000_000, 200_000_000)):
                self.assertIs(type(result[i]), int)
                answers = dict(N=min(old[i], nav // unit), D=0, U=nav // unit)
                self.assertEqual(result[i], answers[codes[i]])
        self.assertEqual(target(199_999_999, (0, 0), "UU"), (1, 0))
        self.assertEqual(target(200_000_000, (0, 0), "UU"), (2, 1))
        self.assertEqual(target(NAV, (1000, 4500), "NN"), (1000, 500))
        self.assertEqual(target(NAV, (751, 376), "NN"), (751, 376))
        self.assertEqual(target(10**32 - 1, (0, 0), "UU"), (10**24 - 1, 5 * 10**23 - 1))


class CertificateTests(unittest.TestCase):
    def test_scenario_derivatives_both_coordinates(self):
        # Независимое вычисление по четырем парам, без factors и спаривания формулы
        rates = {"U": (2, 4), "N": (-2, 2), "D": (-4, -2)}
        for r in cases():
            proof = certificate(r["nav"], (r["old_a"], r["old_b"]), r["codes"])
            x, u = proof["x"], proof["u"]
            codes = r["codes"]
            assert type(codes) is str
            for j in (0, 1):
                for sign, side in ((-1, "left"), (1, "right")):
                    slope = 0
                    for a, b in product(*(rates[c] for c in codes)):
                        w = (1 + (a*x[0] + b*x[1])/100
                             - FEE * (abs(x[0]-u[0]) + abs(x[1]-u[1])))
                        self.assertGreater(w, 0)
                        trade = sign if x[j] == u[j] else (1 if x[j] > u[j] else -1)
                        slope += (Q((a, b)[j], 100) - FEE * trade) / (4*w)
                    self.assertEqual(slope, proof[side][j])
            self.assertTrue(proof["valid"])

    def test_equality_and_neighbor(self):
        for b, codes, threshold in ((0, "ND", Q(1, 25000)), (500, "NN", Q(5, 124999)),
                                    (500, "NU", Q(503003, 12612775150))):
            proof = certificate(NAV, (1000, b), codes, fee=threshold)
            self.assertEqual(proof["left"][0], 0)
            self.assertTrue(proof["valid"])
            lower = certificate(NAV, (1000, b), codes, fee=threshold - Q(1, 10**12))
            self.assertFalse(lower["valid"])
        self.assertFalse(certificate(NAV, (1000, 500), "NN", fee=Q(1, 25000))["valid"])
        self.assertFalse(certificate(NAV, (1000, 4500), "ND", fee=Q(1, 25000))["valid"])

    def test_uniform_bounds_and_lot_counterexample(self):
        lo, hi = Q(400016, 10**10), Q(400017, 10**10)
        self.assertFalse(universal(lo))
        self.assertTrue(universal(hi))
        self.assertTrue(universal(FEE))
        for fee, valid in ((lo, False), (hi, True)):
            self.assertEqual(certificate(NAV, (1000, 4500), "NN", fee=fee)["valid"], valid)
        for r in boundaries():
            self.assertEqual(Q(r["condition"]) >= 0, Q(r["left_a"]) >= 0)
            if r["case"] == "contract":
                self.assertTrue(r["valid"])
            if r["case"] == "simple" and not r["turnover"]:
                self.assertFalse(r["less_one_better"])
            if r["case"] == "low" and not r["turnover"] and r["codes"] == "ND":
                f, h, a, c = Q(3, 100000), Q(1, 10000), Q(1, 50), Q(1, 10)
                gain = ((1-f*h)**2 - (a*(c-h))**2)**2 - (1 - (a*c)**2)**2
                self.assertGreater(gain, 0)
                self.assertEqual(gain, r["less_one_product_delta"])
