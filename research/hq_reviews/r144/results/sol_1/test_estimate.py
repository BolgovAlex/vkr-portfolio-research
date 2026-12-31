from math import log, nextafter
import unittest

import numpy as np

from api import estimate, prepare
from publication import disclose
from run import criterion, feed, perfect_information


def month(h, b, m, mix, by_h):
    return dict(g=dict(H=h, B=b, M=m), choice=dict(mix=mix, H=by_h, B="B", fee="H"))


class EstimateTest(unittest.TestCase):
    def test_switch_direction_is_distinct_from_the_sign_of_its_payoff(self):
        examples = (month(1, 1.25, 1, "B", "H"), month(1, 1.5, 1, "H", "B"),
                    month(1.4, 1, 1, "B", "B"))
        estimate_h = estimate(examples, "by_H")
        self.assertAlmostEqual(estimate_h["plus"], log(1.25) / 3)
        self.assertAlmostEqual(estimate_h["minus"], -log(1.5) / 3)
        self.assertAlmostEqual(estimate_h["mean"], estimate_h["plus"] + estimate_h["minus"])
        estimate_fixed = estimate(examples, "H")
        self.assertAlmostEqual(estimate_fixed["mean"], (log(1.25) - log(1.4)) / 3)
        self.assertIsNone(estimate_fixed["plus"])
        self.assertIsNone(estimate_fixed["minus"])

    def test_identity_keeps_zero_with_a_common_nonzero_fee(self):
        row = dict(g=dict(H=0.9997, B=0.9997, M=0.9997), choice=dict.fromkeys(("mix", "H", "B", "fee"), "H"))
        self.assertEqual(estimate((row,) * 12, "by_H"), dict(mean=0, low=0, high=0, plus=0, minus=0))
        self.assertEqual(criterion(0, 0, 0, 0), "IDENTITY")

    def test_strict_equivalence_and_advantage_thresholds(self):
        edge = feed.DELTA
        self.assertEqual(criterion(0, -edge, edge, 1), "UNKNOWN")
        self.assertEqual(criterion(0, -edge / 2, edge / 2, 1), "EQUIVALENT")
        self.assertEqual(criterion(edge, nextafter(0, 1), 2 * edge, 1), "ADVANTAGE")
        self.assertEqual(criterion(-edge, -2 * edge, -edge / 2, 1), "CONTROL_ADVANTAGE")

    def test_perfect_information_does_not_add_m_to_the_two_actions(self):
        examples = (month(2, 1, 4, "B", "H"), month(1, 2, 4, "H", "B"))
        best, ceilings, regret = perfect_information(prepare(examples))
        self.assertEqual(best, "H")
        self.assertEqual(ceilings["H"], (0, log(2)))
        self.assertTrue(all(gap < 0 for gap in ceilings["M"]))
        self.assertEqual(regret, (log(2), log(2)))


class PublicationTest(unittest.TestCase):
    def test_dense_total_does_not_disclose_a_sparse_switch_direction(self):
        to_b = np.array([0.125, 0.0625] * 6)
        to_h = np.array([1 / 16] * 4 + [0.0] * 8)
        groups = dict(total=(to_b + to_h,), b=(to_b,), h=(to_h,), interval=(to_b, to_h))
        self.assertEqual(disclose(groups, [True] * 12), {"total"})
