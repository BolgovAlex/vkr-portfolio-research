from fractions import Fraction as R
from math import log
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r137 import feed
from r137.results.astra.api import BUY, SELL, certificate
from r137.results.astra.geometry import inspect


def sample(c, e, w, mode) -> dict:
    return dict(c=c, e=e, targets={"robust": w},
                plans={("robust", mode): feed.construct(c, e, w, mode)})


class Boundaries(unittest.TestCase):
    def test_no_cash_exit_zero_target_and_moving_cap(self):
        for mode in feed.MODES:
            s = sample((.125, .125, 0.), .75, (.1, 0., .1), mode)
            plans = s["plans"]["robust", mode]
            cert = certificate(s, "robust", mode)
            result = inspect(s, "robust", mode)
            self.assertEqual(set(cert), {"lower","upper","residual"})
            expected = ((1-SELL)/(10-SELL) if mode == "delayed"
                        else 2*(1-SELL)/(10+BUY-SELL))
            self.assertLessEqual(R(cert["lower"]), expected)
            self.assertGreaterEqual(R(cert["upper"]), expected)
            self.assertLess(cert["upper"] - cert["lower"], 1e-14)
            self.assertEqual(plans["retain"]["v"][1], 0.)
            self.assertEqual(result["equal_optimum"], mode == "available")
            if mode == "delayed":
                self.assertEqual(plans["radial"]["F"], 0.)
                self.assertEqual(plans["matched"]["F"], 0.)
                self.assertEqual(plans["retain"]["B"], 0.)
                self.assertTrue(result["separated"])
                self.assertLess(log(plans["retain"]["A"] - .1*plans["retain"]["F"]),
                                log(plans["radial"]["A"]))

    def test_empty_and_matched(self):
        for mode in feed.MODES:
            s = sample((), .75, (), mode)
            self.assertTrue(inspect(s, "robust", mode)["equal_optimum"])
            self.assertEqual(certificate(s, "robust", mode)["upper"], 0.)
        s = sample((.08, 0.), .90, (.08, .08), "delayed")
        self.assertTrue(inspect(s, "robust", "delayed")["turnover_saved"])
        packages = s["plans"]["robust","delayed"]
        self.assertAlmostEqual(packages["matched"]["turn"], .98-packages["radial"]["F"])
