"""Вымышленные множители и заявки без чтения исторического потока"""

import sys
import unittest
from math import fsum, log
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r143 import feed
from r143.results.astra.api import bound
from r143.results.astra.report import decision, safe
from r143.results.astra.run import validate_group


def trial(*factors):
    return bound(tuple(dict(g=dict(base=1.0, hist=x)) for x in factors), "hist")


class TestBound(unittest.TestCase):
    def test_second_tangent_changes_conclusion(self):
        value = trial(1.2, 0.801)
        self.assertGreater(value["tangent0"], feed.DELTA)
        self.assertLess(value["tangent1"], 0)
        self.assertGreater(value["upper"], 0)
        self.assertEqual(decision(value), "EXCLUDED")
        self.assertEqual(decision(trial(1.2, 0.802)), "UNKNOWN")

    def test_flat_and_endpoint_cases(self):
        self.assertEqual(trial(1, 1), dict(endpoint=0, tangent0=0, tangent1=0, upper=0))
        self.assertEqual(trial(0.9, 0.8)["upper"], 0)
        value = trial(1.1, 1)
        self.assertEqual(value["upper"], value["endpoint"])
        self.assertAlmostEqual(value["endpoint"], log(1.1) / 2)
        self.assertEqual(decision(value), "REACHED_AT_ENDPOINT")
        with self.assertRaises(ValueError):
            bound((), "hist")
        with self.assertRaises(ValueError):
            trial(0)

    def test_moving_control_breaks_tangent(self):
        left = trial(1.02, 0.98)
        right = trial(1.1, 0.9)
        self.assertAlmostEqual(left["tangent0"] - right["tangent0"], 0)
        self.assertGreater(left["endpoint"] - right["endpoint"], feed.DELTA)
        with self.assertRaises(ValueError):
            bound((dict(g=dict(base=1, equal=1)),), "equal")

    def test_stop_without_reversal_on_both_sides(self):
        x = (0.07, 0.03, 0.02, 0.08, 0.04)
        c = (0.06, 0.00, 0.03, 0.09, 0.04)
        h = (0.02, 0.08, 0.08, 0.02, 0.04)
        fee = feed.FEE * fsum(feed.sides(c, 0, x))
        goals, groups = feed.decide(x, h, c, 0.0, fee)
        for side in ("buy", "sell"):
            validate_group(dict(c=c, h=h, goals=goals, groups=groups, fee=fee), side)
            self.assertAlmostEqual(groups[side]["hist"], 0.01)
        for i in (0, 2, 4):
            self.assertAlmostEqual(goals["hist"][i], c[i])

    def test_hidden_small_difference(self):
        old = [0.01] * 20
        new = [0.02] * 4 + [0.01] * 15 + [0.01 + 1e-11]
        self.assertFalse(safe([new], [old]))
        new[-1] = 0.02
        self.assertTrue(safe([new], [old]))
