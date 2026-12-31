from math import fsum
import unittest

from api import ANCHORS, components, decompose
from publication import disclose


def month(a, b, returns, fx=0.0, fy=0.0):
    gx = 1 + fsum(x * r for x, r in zip(a, returns, strict=True)) - fx
    gy = 1 + fsum(y * r for y, r in zip(b, returns, strict=True)) - fy
    return dict(a=a, b=b, r=returns, m=fsum(returns) / len(returns) if returns else 0.0,
                gx=gx, gy=gy, fx=fx, fy=fy)


class ComponentsTest(unittest.TestCase):
    def test_same_gap_with_different_leaders(self):
        trial = dict(months=(month((0.5, 0, 0), (0, 0.25, 0), (-0.5, -0.125, 0.5)),), k=(1.0,))
        _, values, stable = decompose(trial)
        self.assertAlmostEqual(values["equal", "exposure"], 1 / 96)
        self.assertAlmostEqual(values["equal", "selection"], 5 / 24)
        self.assertEqual(values["candidate", "exposure"], 0.125)
        self.assertEqual(values["candidate", "selection"], 0.09375)
        self.assertFalse(stable)
        for guide in ANCHORS:
            self.assertAlmostEqual(values[guide, "exposure"] + values[guide, "selection"], 0.21875)
        part = components(trial)
        self.assertEqual(set(part), {"exposure", "selection", "fees", "stable"})
        self.assertEqual(part["exposure"], values["equal", "exposure"])

    def test_cash_month_keeps_exit_fee_and_k_is_not_normalized(self):
        trial = dict(months=(month((), (), (), fx=1 / 64),), k=(2.0,))
        self.assertEqual(components(trial), dict(exposure=0, selection=0, fees=1 / 32, stable=False))

    def test_empty_one_side_and_strict_lead(self):
        trial = dict(months=(month((0, 0), (0.25, 0), (-0.5, 0.25)),), k=(1.0,))
        _, values, _ = decompose(trial)
        self.assertEqual(values["control", "exposure"], -0.125)
        self.assertEqual(values["control", "selection"], 0)
        self.assertEqual(values["candidate", "exposure"], values["equal", "exposure"])
        tied = dict(months=(month((0.5, 0), (0, 0.25), (-0.5, 0.0)),), k=(1.0,))
        _, results, stable = decompose(tied)
        self.assertEqual(results["candidate", "selection"], results["candidate", "exposure"])
        self.assertFalse(stable)

    def test_sign_when_the_spread_comes_from_selection_only(self):
        trial = dict(months=(month((0.5, 0), (0, 0.5), (-0.5, -0.125), fx=1 / 64),), k=(1.0,))
        self.assertEqual(components(trial),
                         dict(exposure=0, selection=0.1875, fees=1 / 64, stable=True))


class PublicationTest(unittest.TestCase):
    def test_protects_transfer_and_residual_after_other_releases(self):
        a = (0.125, 0.0625) * 6
        b = (0.25, 0.0, 0.125) * 4
        rare = (1 / 16,) * 4 + (0.0,) * 8
        neighbor = tuple(x + d for x, d in zip(a, rare, strict=True))
        total = tuple(x + y + d for x, y, d in zip(a, b, rare, strict=True))
        public = disclose(dict(a=a, neighbor=neighbor, b=b, total=total), (), (rare,))
        self.assertEqual(public, {"a", "b"})
