"""Изолированные проверки лестницы и различия состояний"""
from fractions import Fraction as Q
from itertools import product
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from staircase import Cell, Request, Staircase, reserve
from pairs import FE, rights_view
from run import examples


class Tests(unittest.TestCase):
    def test_examples(self):
        crossing, same = examples()
        self.assertEqual((crossing["buy_a"], crossing["buy_b"]), (0, 1))
        self.assertEqual((same["buy_a"], same["buy_b"]), (0, 0))

    def test_exact_touch_and_simultaneous(self):
        s = Staircase({"a": Request(1, 3, 125), "b": Request(0, 4, 201)})
        t = s.full/2
        self.assertEqual(s.package(t-Q("0.000001")), {"a": 0, "b": 1})
        self.assertEqual(s.package(t), {"a": 1, "b": 2})
        self.assertEqual(s.cell(t), Cell(t, 3*s.full/4))
        self.assertFalse(s.equivalent(t, 3*s.full/4))
        self.assertTrue(s.equivalent(t, t+Q("0.000001")))

    def test_saturated(self):
        s = Staircase({"a": Request(0, 3, 110)})
        self.assertEqual(s.cell(s.full), Cell(s.full, None))
        self.assertTrue(s.equivalent(1000, s.full))
        self.assertFalse(s.equivalent(s.full, s.full-Q("0.000001")))

    def test_no_buys_and_no_request(self):
        for lines in ({}, {"a": Request(0, 0, 0)}, {"s": Request(3, 1, 700)}):
            s = Staircase(lines)
            self.assertEqual(s.full, 0)
            self.assertEqual(s.cell(0), Cell(Q(0), None))
            self.assertTrue(s.equivalent(0, 10000))

    def test_no_sale_funding_or_rescaling(self):
        s = Staircase({"buy": Request(0, 1, 100), "sell": Request(5, 0, 500)})
        self.assertEqual(s.full, Q("1.0003"))
        self.assertEqual(s.package(1), {"buy": 0, "sell": -5})
        self.assertEqual(s.package(s.full), {"buy": 1, "sell": -5})

    def test_unused_cash_is_not_reallocated(self):
        s = Staircase({"a": Request(0, 1, 10), "b": Request(0, 1, 1000)})
        self.assertEqual(s.package(5), {"a": 0, "b": 0})
        self.assertTrue(s.equivalent(0, 5))

    def test_independent_threshold_sets(self):
        # Сравнение по полному набору пересеченных порогов, без функции floor
        for n, k in product(range(4), repeat=2):
            s = Staircase({"a": Request(0, n, 201), "b": Request(0, k, 99)})
            full = Q((201*n+99*k)*10003, 10**6)
            levels = sorted({full*j/q for q in (n, k) for j in range(1, q+1)})
            probes = {Q(0), full+1, *levels, *(v-Q("0.000001") for v in levels)}
            for a in probes:
                actual = s.package(a)
                self.assertLessEqual(reserve(s.lines, actual), a)
                for b in probes:
                    expected = not any(min(a, b) < t <= max(a, b) for t in levels)
                    self.assertEqual(s.equivalent(a, b), expected)
                    self.assertEqual(actual == s.package(b), expected)

    def test_zero_right_changes_history(self):
        other = ("X", "origin")
        args = (frozenset({FE, other}), frozenset(), FE)
        old = rights_view(*args, "PRESERVE")
        new = rights_view(*args, "CLOSE")
        self.assertEqual(new, ({other}, {FE}))
        self.assertNotEqual(old, new)
        with self.assertRaises(ValueError):
            rights_view(*new, FE, "CLOSE")

    def test_invalid_inputs(self):
        for args in json.loads('[[1,-1,100],[0,1,0],[0,1.5,10]]'):
            with self.assertRaises(ValueError):
                Request(*args)
        with self.assertRaises(ValueError):
            Staircase({}).package(-1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
