import json
from math import log, log1p
from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r136 import feed
from r136.results.astra.api import certificate


def case(h, b) -> dict:
    # G(y) = 1, G(z) = заданному отношению, включая комиссию по двум сторонам
    f = .095

    def scenarios(ratios):
        return np.array([[0., (q - 1.) / f + 2 * feed.BASE] for q in ratios])

    base = dict(ready=True, x=(0., f), c=(f, 0.), e=0., H=scenarios(h), B=scenarios(b))
    return feed.make(base, feed.BASE)


class Certificate(unittest.TestCase):
    def test_strict_improvement_under_both_models(self):
        k = 1.1
        s = case([k]*51 + [1/k]*49, [k]*49 + [1/k]*51)
        scores = certificate(s)
        self.assertEqual(tuple(scores), feed.RULES)
        self.assertAlmostEqual(s["lambdas"]["robust"], .5)
        bound = .01 * log(k)
        premium = log((1+k) / (2 * k**.5))
        for name in ("half", "robust"):
            self.assertAlmostEqual(scores[name]["bound"], bound, places=14)
            self.assertAlmostEqual(scores[name]["regret"], bound - premium, places=14)
            self.assertLess(scores[name]["regret"], 0)
        json.dumps(scores, allow_nan=False)
        # Точечное распределение на одном из наблюдаемых сценариев вне отрезка смесей
        self.assertGreater(log(2*k/(1+k)), bound)

    def test_bound_and_minimax_differ(self):
        s = case([1.21], [10/11])
        robust = certificate(s)["robust"]
        self.assertAlmostEqual(s["lambdas"]["robust"], 2/3)
        self.assertAlmostEqual(robust["bound"], 2*log(1.1)/3)
        self.assertAlmostEqual(robust["regret"], -log1p(-2/33))
        exact = -log1p(-21/352)
        self.assertLess(exact, robust["regret"])

    def test_coinciding_ends_and_cash(self):
        zero = {name:dict(bound=0., regret=0.) for name in feed.RULES}
        self.assertEqual(certificate(dict(ready=False)), zero)
        self.assertEqual(certificate(dict(ready=True, y=(.025,), z=(.025,))), zero)

    def test_one_float_step(self):
        step = float(np.spacing(.05))
        s = feed.make(dict(ready=True, e=0., c=(.05,.05), x=(.05-step,.05+step),
                           H=np.array([[0.,.1]]), B=np.array([[.1,0.]])), feed.BASE)
        result = certificate(s)["robust"]
        self.assertGreater(result["regret"], 0.)
        self.assertAlmostEqual(result["regret"]/result["bound"], 1., places=13)
