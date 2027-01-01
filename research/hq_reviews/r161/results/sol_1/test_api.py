from math import log
import unittest

import numpy as np

from api import curvature, feed, own_status
from run import _safe, additional, terms


def counters_fixture():
    delta, pad = feed.DELTA, feed.PAD
    return {
        "choice": True,
        "p": {"H": (0.0,), "XH": (2 * feed.EPS,), "B": (0.0,), "XB": (feed.EPS,)},
        "limits": {"H": (delta + 2 * pad, delta + 3 * pad), "B": (delta, delta + pad)},
        "f": {"H": {"H": 0.0}, "B": {"B": 0.0}},
        "regrets": {"H": (delta + pad, delta + 3 * pad), "B": (delta, delta + pad),
                    "XH": (0, delta), "XB": (delta + pad, delta + 3 * pad)},
        "bound": (0, delta),
    }


class CurvatureTests(unittest.TestCase):
    def test_choice_denominator_and_strict_own_failure(self):
        row = counters_fixture()
        result = curvature((row, dict(row, choice=False)))
        self.assertEqual(result["H"], {
            "changed": 1, "own_fail": 1,
            "linear_status": {"YES": 0, "NO": 1, "UNKNOWN": 0},
            "exact_status": {"YES": 1, "NO": 0, "UNKNOWN": 0},
        })
        self.assertEqual(result["B"]["changed"], 0)
        self.assertEqual(result["B"]["own_fail"], 0)
        self.assertEqual(own_status(row, "B"), "UNKNOWN")

    def test_distinct_optima_can_have_a_common_package(self):
        row = counters_fixture()
        row["p"]["XH"] = (3 * feed.EPS,)
        extra = additional((row,))
        self.assertEqual(extra["optima_status"]["different"]["YES"], 1)
        self.assertEqual(extra["either"]["linear"]["UNKNOWN"], 1)
        self.assertEqual(extra["either"]["exact"]["YES"], 1)

    def test_curvature_reverses_the_linear_ranking(self):
        p = {"U": (0.05, 0.05), "H": (0.1, 0.0), "XH": (1 / 18, 0.1 - 1 / 18)}
        row = dict(A=1, ready=True, hold=(0.0, 0.0), x=p, p=p,
                   paths={"H": np.array(((1.0, 0.0), (-0.9, 0.0)))})
        row["f"] = {"H": {k: feed.criterion(row, "H", v)[0] for k, v in p.items()}}
        linear = terms(row, "H", "H")
        exact = terms(row, "H", "XH")
        self.assertGreater(linear[0], exact[0])
        self.assertLess(sum(linear), 0)
        self.assertGreater(sum(exact), 0)
        self.assertAlmostEqual(sum(exact) - sum(linear), log((361 / 360) / (1001 / 1000)) / 2)

    def test_support_protects_subtraction_of_published_step(self):
        old = (0.02,) * 8
        self.assertFalse(_safe(((0.03,) * 4 + (0.02,) * 4,), (old,)))
        self.assertTrue(_safe(((0.03,) * 5 + (0.02,) * 3,), (old,)))
        self.assertTrue(_safe((old,), (old,)))
