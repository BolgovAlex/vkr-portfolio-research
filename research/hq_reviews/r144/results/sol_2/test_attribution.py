from math import fsum, log, log1p
import unittest

from api import attribution
from release import Release


def row(points, rates, mix="B", by_h="H"):
    factors = {
        label: fsum((point["A"], *(amount * rate for amount, rate in zip(point["x"], rates, strict=True)
                                  if amount)))
        for label, point in points.items()
    }
    return dict(points=points, r=rates, g=factors, choice=dict(mix=mix, H=by_h))


class TestAttribution(unittest.TestCase):
    def test_two_orders_and_control_codes(self):
        points = {
            "H": dict(A=1.0, x=(0.0, 0.2)),
            "B": dict(A=0.9997, x=(0.5 * 0.9997, 0.0)),
            "M": dict(A=1.0, x=(0.0, 0.0)),
        }
        trial = row(points, (0.25, -0.3), by_h="B")
        fixed = attribution(iter((trial,)), "H")
        f00, f10, f01, f11 = map(log1p, (-0.06, -0.15, 0.05, 0.125))
        self.assertAlmostEqual(fixed["exposure"], (f10 - f00 + f11 - f01) / 2)
        self.assertAlmostEqual(fixed["composition"], (f01 - f00 + f11 - f10) / 2)
        self.assertAlmostEqual(fixed["cost"], log(0.9997))
        self.assertAlmostEqual(fixed["total"], log(0.9997 * 1.125 / 0.94))
        self.assertAlmostEqual(fixed["downside"], -0.06)
        self.assertEqual(set(attribution((trial,), "by_H").values()), {0.0})
        self.assertAlmostEqual(attribution((trial,), "M")["total"], log(0.9997 * 1.125))

    def test_empty_stock_leg_and_zero_position_without_return(self):
        points = {
            "H": dict(A=0.9995, x=(0.0, 0.0)),
            "B": dict(A=1.0, x=(0.0, 0.4)),
            "M": dict(A=1.0, x=(0.0, 0.0)),
        }
        positive = row(points, (None, 0.08))
        forward = attribution((positive,), "H")
        reverse = attribution((row(points, (None, 0.08), mix="H"),), "B")
        self.assertEqual(forward["composition"], 0.0)
        self.assertAlmostEqual(forward["exposure"], log1p(0.4 * 0.08))
        for key in forward:
            self.assertAlmostEqual(forward[key], -reverse[key])
        both_empty = attribution((row(points, (None, 0.08), mix="H"),), "M")
        self.assertEqual((both_empty["composition"], both_empty["exposure"]), (0.0, 0.0))
        self.assertAlmostEqual(both_empty["total"], log(0.9995))

    def test_double_fee_is_detected(self):
        points = {
            "H": dict(A=1.0, x=(0.0,)),
            "B": dict(A=0.9997, x=(0.6 * 0.9997,)),
            "M": dict(A=1.0, x=(0.0,)),
        }
        trial = row(points, (0.01,))
        self.assertAlmostEqual(trial["g"]["B"], 1.0056982)
        self.assertAlmostEqual(attribution((trial,), "H")["total"], log(1.0056982))
        trial["g"]["B"] -= 0.0003
        with self.assertRaisesRegex(ValueError, "Сверка множителя"):
            attribution((trial,), "H")

    def test_missing_held_outcome_and_nonpositive_factor(self):
        points = {name: dict(A=1.0, x=(1.0,)) for name in ("H", "B", "M")}
        trial = row(points, (0.0,))
        trial["r"] = (None,)
        with self.assertRaisesRegex(ValueError, "Исход удерживаемой бумаги"):
            attribution((trial,), "M")
        with self.assertRaisesRegex(ValueError, "Сверка множителя"):
            attribution((row(points, (-1.0,)),), "M")

    def test_mean_keeps_the_cash_month(self):
        points = {
            "H": dict(A=1.0, x=(0.0,)),
            "B": dict(A=1.0, x=(0.5,)),
            "M": dict(A=1.0, x=(0.0,)),
        }
        active = row(points, (-0.2,))
        cash = row({name: dict(A=0.9997, x=()) for name in points}, ())
        comparison = attribution((active, cash), "by_H")
        self.assertAlmostEqual(comparison["total"], log(0.9) / 2)
        self.assertAlmostEqual(comparison["downside"], 0.05)


class TestRelease(unittest.TestCase):
    def test_overlapping_wide_means_cannot_reveal_one_month(self):
        guard = Release(40)
        base = [x / 1000 for x in range(40)]
        self.assertIsNotNone(guard.mean(base, 100))
        changed = base.copy()
        changed[15] += 0.003
        self.assertIsNone(guard.mean(changed, 100))
        self.assertEqual(guard.mean([3 * value for value in base], 100), 5.85)

    def test_sparse_group_does_not_change_guard_and_identity_is_safe(self):
        guard = Release(40)
        base = [x / 1000 for x in range(40)]
        contribution = [0.01] * 4 + [0.0] * 36
        self.assertFalse(guard.allow((base, contribution)))
        self.assertEqual(len(guard.basis), 1)
        self.assertEqual(guard.mean([0.0] * 40, 100, identical=True), 0.0)
        self.assertIsNone(guard.mean([0.0] * 40, 100))
