"""Синтетические проверки порога потери без обращений к данным"""
from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bounds import Comparison, EPS, MICRO, fixed, sign
from inputs import index


def constant(g, h, nav: int | Q = 100):
    return Comparison((Q(g),)*60, (Q(h),)*60, Q(nav))


class Tests(unittest.TestCase):
    def test_equal_books(self):
        same = constant("1.01", "1.01")
        self.assertEqual(same.bracket(), (0, 0))
        self.assertEqual(same.gap(Q(0)), 0)
        self.assertLess(same.gap(MICRO), 0)
        self.assertIsNone(constant("0.9", "1").bracket())

    def test_exact_touch(self):
        case = constant("1.001", "1")
        cap = Q(100)/1000
        self.assertEqual(case.bracket(), (cap, cap))
        self.assertEqual([sign(case.gap(x)) for x in (cap-MICRO, cap, cap+MICRO)], [1, 0, -1])
        self.assertEqual(case.witness(cap)["rounding"], "UNKNOWN")

    def test_domain(self):
        for value in ("0", "-1"):
            with self.assertRaisesRegex(ValueError, "domain"):
                constant("1", value)
            with self.assertRaisesRegex(ValueError, "domain"):
                constant(value, "1")
        for x in (-1, 100, 101):
            with self.assertRaisesRegex(ValueError, "domain"):
                constant("1", "0.5").gap(Q(x))
        with self.assertRaisesRegex(ValueError, "count"):
            Comparison((Q(1),), (Q(1), Q(1)), Q(10))

    def test_domain_last_grid_cell(self):
        # Порог лежит между последним целым микродолларом и границей области
        case = constant("1", "0.0000000035", 1)
        bracket = case.bracket()
        if bracket is None:
            self.fail("Ожидался положительный порог")
        lo, hi = bracket
        self.assertTrue(lo <= Q("0.9999999965") <= hi < 1 and hi-lo <= MICRO)

    def test_commission_once(self):
        # Оборот 100, переход к покупке за 105 меняет комиссию с 0,03 на 0,0315
        nav = Q(1000)
        mark, limit = nav-Q("0.03"), nav-5-Q("0.0315")
        case = constant(mark/nav, limit/nav, nav)
        x = mark-limit
        self.assertEqual(case.gap(x), 0)
        self.assertEqual(x, Q("5.0015"))
        self.assertGreater(case.gap(Q(5)), 0)
        self.assertLess(case.gap(x+Q("0.0015")), 0)
        self.assertLess(case.gap(x+Q("0.03")), 0)
        self.assertEqual(case.bracket(), (x, x))

    def test_order_and_nonconstant(self):
        a = (Q("0.9"), Q("1.3"))
        b = (Q("0.8"), Q("1.1"))
        case = Comparison(a, b, Q(123))
        self.assertEqual(case.bracket(), Comparison(a[::-1], b, Q(123)).bracket())
        bracket = case.bracket()
        if bracket is None:
            self.fail("Ожидался положительный порог")
        lo, hi = bracket
        self.assertTrue(case.gap(lo) > 0 > case.gap(hi) and hi-lo == MICRO)
        self.assertEqual(case.gap(lo), (a[0]-lo/123)*(a[1]-lo/123)-b[0]*b[1])

    def test_uncertainty(self):
        case = constant(1+EPS, 1)
        w = case.witness(Q(0))
        self.assertEqual((w["sign"], w["min_sign"], w["max_sign"]), (1, -1, 1))
        self.assertEqual(w["rounding"], "UNKNOWN")
        self.assertEqual(constant("1.1", "1").witness(Q(0))["rounding"], "PASS")

    def test_duplicate_key_and_decimals(self):
        with self.assertRaisesRegex(ValueError, "key"):
            index([{"k": "a"}]*2, "k")
        self.assertEqual(fixed(Q("123.000001"), 6), "123.000001")
        with self.assertRaisesRegex(ValueError, "precision"):
            fixed(Q(1, 3), 6)


if __name__ == "__main__":
    unittest.main(verbosity=2)
