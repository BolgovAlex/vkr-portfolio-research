"""Возврат комиссии при смене хвоста и при равных ES"""

from math import prod
import unittest

from api import _refund, charges
from run import Measure, publishable


def two_windows():
    months = tuple(
        dict(gx=0.70 if i == 0 else 0.7001 if i == 12 else 1.0,
             gy=0.75 if i == 0 else 0.76 if i == 12 else 1.0,
             fx=0.0003 if i == 0 else 0.0, fy=0.0002 if i == 0 else 0.0,
             r=() if i == 0 else (0.0,))
        for i in range(13)
    )
    x = tuple(1 - prod(m["gx"] for m in months[i : i + 12]) for i in (0, 1))
    y = tuple(1 - prod(m["gy"] for m in months[i : i + 12]) for i in (0, 1))
    return dict(x=x, y=y, wx=(1.0, 0.0), wy=(1.0, 0.0),
                w=(1.0, 0.0), k=(1.25,) + (1.0,) * 11 + (0.0,), months=months)


class ChargesTests(unittest.TestCase):
    def test_tail_shift_makes_the_endpoint_bound_strict(self):
        case = two_windows()
        z = charges(case)
        self.assertAlmostEqual(z["candidate"], 1.25 * 0.0003)
        self.assertAlmostEqual(z["control"], 1.25 * 0.0002)
        self.assertEqual(z["difference"], z["candidate"] - z["control"])
        self.assertAlmostEqual(z["refund_bound"], 0.0003)
        restored = tuple(1 - prod(m["gx"] + m["fx"] for m in case["months"][i : i + 12])
                         for i in (0, 1))
        improvement = max(case["x"]) - max(restored)
        self.assertAlmostEqual(improvement, 0.0001)
        self.assertLess(improvement, z["refund_bound"])
        self.assertLess(z["difference"], z["refund_bound"])

    def test_equal_es_chooses_candidate_and_larger_control_uses_its_tail(self):
        case = two_windows()
        tie = dict(case, y=case["x"])
        self.assertEqual(_refund(tie).side, "x")
        larger_control = dict(case, y=(0.31, 0.25))
        self.assertEqual(_refund(larger_control).side, "y")
        self.assertAlmostEqual(charges(larger_control)["refund_bound"], 0.0002)

    def test_small_fee_survives_without_subtracting_rounded_products(self):
        tiny = 1e-18
        m = dict(gx=1.0, gy=1.0, fx=tiny, fy=0.0)
        case = dict(x=(0.0,), y=(0.0,), wx=(1.0,), wy=(1.0,), w=(1.0,),
                    k=(1.0,) * 12, months=(m,) * 12)
        self.assertGreater(charges(case)["refund_bound"], 0.0)
        self.assertAlmostEqual(charges(case)["refund_bound"] / tiny, 12.0)


class DisclosureTests(unittest.TestCase):
    def test_overlap_does_not_make_one_original_month_publishable(self):
        measure = Measure((0.0003,) + (0.0,) * 14, (0.000025,) * 12)
        self.assertFalse(publishable([measure], []))
        base = Measure((0.1,) * 9)
        complement = Measure((0.1,) * 8 + (0.2,))
        self.assertTrue(publishable([base], []))
        self.assertFalse(publishable([complement], [base]))


if __name__ == "__main__":
    unittest.main()
