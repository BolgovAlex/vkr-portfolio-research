import sys
import unittest
from math import log
from pathlib import Path

import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r135 import feed
from r135.results.astra import aggregate as agg
from r135.results.astra.metrics import effect, quality, quarter, scopes


class Quality(unittest.TestCase):
    def test_quarter(self):
        slots, cut = quarter([1, 4, 4, 2, 5, 4])
        self.assertTrue(cut)
        np.testing.assert_array_equal(slots, [0, 1/3, 1/3, 0, 1, 1/3])
        self.assertAlmostEqual(slots.sum(), 2)
        q = quality([4,3,3,2,1], [.2,.1,.3,0.,-.1])
        self.assertAlmostEqual(q["edge"], 1000)
        self.assertTrue(q["cut"])
        self.assertFalse(quarter([1,1,1,1,2,2])[1])

    def test_rank_with_ties(self):
        q = quality([1,2,2,4], [-1,0,1,2])
        self.assertAlmostEqual(q["rho"], np.sqrt(.9))
        q = quality([1,1,1,1], [-1,0,1,2])
        self.assertIsNone(q["rho"])
        self.assertEqual(q["edge"], 0)
        self.assertIsNone(quality([0,2,3,4], [1]*4)["rho"])
        self.assertIsNone(feed.propose(dict(x=[.03]*4, c=[.02]*4, fee=.0001), [1]*4))

    def test_missing(self):
        q = quality([1,2,3,4], [None,0,1,2])
        self.assertIsNone(q["rho"])
        self.assertIsNone(q["edge"])

    def test_paired(self):
        rows: list[dict] = [dict(rank_ok=False)]
        for a,b in [(1.,-1.),(None,1.),(.5,.5)]:
            rows.append(dict(rank_ok=True, metrics={"a":{"rho":a},"b":{"rho":b}}))
        result, series = {}, {}
        agg.comparison(rows, "a", "b", result, "rho", series)
        self.assertEqual(result["rho_n"], 2)
        self.assertEqual(result["rho_diff"], 1.)
        self.assertEqual(result["rho_ties"], 1)
        self.assertEqual(result["rho_win_share"], .5)
        self.assertEqual(series["a","b","rho"], [None,2.,None,0.])

    def test_calendar(self):
        n = 7
        idx = np.random.default_rng(1729).integers(n, size=(5,2))
        expected = np.array([np.bincount([(i+k)%n for i in row for k in range(6)][:n],
                                         minlength=n) for row in idx])
        np.testing.assert_array_equal(agg.calendar(n,6,5), expected)
        series = {("a","b","rho"):[.5,None,None,None,.5,None,None],
                  ("c","b","rho"):[None]*n}
        for r in agg.intervals("SYNTHETIC", series):
            if r["left"] == "a":
                self.assertEqual((r["lower"], r["upper"]), (.5,.5))
            else:
                self.assertEqual(r["status"], "UNKNOWN")

    def test_scope_before_outcome(self):
        rows = [dict(ready=True, end=feed.STRICT_END, rank_ok=True, link_ok=False),
                dict(ready=True, end="2019-07-31", rank_ok=True, link_ok=True)]
        self.assertEqual(scopes(rows), dict(signals=2, ready=2, strict_signals=1,
                                           strict_ready=1, strict_rank_ok=1, strict_link_ok=0))


class Action(unittest.TestCase):
    @staticmethod
    def row() -> dict:
        return dict(order={"fee":.0001}, weights={"a":(.05,.06,.02),"b":(.06,.05,.02)},
                    actual=(.1,.2,None), lost=(1,0,1))

    def test_common_unknown(self):
        r = self.row()
        x = effect(r, "a", "b")
        self.assertIsNone(x["growth"])
        self.assertAlmostEqual(x["simple"], 10.)
        self.assertAlmostEqual(x["lost_value"], -110.)
        self.assertAlmostEqual(x["lost_mass"], -100.)
        self.assertAlmostEqual(x["distance"], 100.)
        self.assertIsNone(effect(r, "a", "a")["growth"])
        self.assertEqual(effect(r, "a", "a")["simple"], 0.)

    def test_changed_unknown(self):
        r: dict = dict(self.row(), actual=(None, .1, .2))
        x = effect(r, "a", "b")
        self.assertIsNone(x["lost_value"])
        self.assertIsNone(x["simple"])
        self.assertIsNone(x["growth"])
        r["lost"] = (0,1,0)
        self.assertAlmostEqual(effect(r, "a", "b")["lost_value"], 110.)

    def test_censor_and_growth(self):
        r = dict(self.row(), actual=(.1,.2,.3), lost=None)
        x = effect(r, "a", "b")
        self.assertIsNone(x["lost_value"])
        self.assertIsNone(x["lost_mass"])
        self.assertAlmostEqual(x["growth"], 10000*log((.9999+.023)/(.9999+.022)))
        self.assertEqual(effect(r, "a", "a")["growth"], 0.)

    def test_zero_and_tiny(self):
        order = dict(x=[1e-13, .02], c=[0, .02], fee=0.)
        self.assertEqual(feed.propose(order, [0.,1.]), (0,1,1e-13))
        self.assertIsNone(feed.propose(order, [1.,0.]))
