import sys
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import numpy as np
from r134.results.astra import diagnosis as d


def example() -> dict:
    job = dict(day="2000-01-31", end="2000-02-29", ready=True, keys=("EX1", "EX2", "EX3"),
               history=[[i/100, (i%2)/20, -i/100] for i in range(40)])
    books = {"H":{"x":(.00,.08,.04)}, "B":{"x":(.04,.04,.00)}}
    nodes = [[.2,.1,.0,-.1,-.2,-.3,-.4,-1.2,-1.8], [0.]*9, [.6]*9]
    return dict(job=job, books=books, nodes=nodes)


def close(values) -> dict:
    books = {b:dict(nav=100000., multiplier=1.,
                    missing_weight=sum(x for x,r in zip(v["x"],values) if r is None))
             for b,v in example()["books"].items()}
    return dict(day="2000-01-31", end="2000-02-29", actual=values, books=books)


class Timing(unittest.TestCase):
    def test_nodes_not_mutated(self):
        s = example()
        previous = deepcopy(s)
        with patch.object(d.feed, "scenarios", wraps=d.feed.scenarios) as spy:
            p = d.prepare(s)
            self.assertEqual(spy.call_count, 2)
            raw = spy.call_args_list[1].args[1]
            self.assertEqual(raw.dtype, np.float64)
            np.testing.assert_array_equal(raw, s["nodes"])
        self.assertEqual(s, previous)
        assert p.estimates is not None and p.means is not None
        self.assertEqual(p.checks["B"], dict(crossing_rows=1, crossing_pairs=8, below_floor=2))
        np.testing.assert_array_equal(p.estimates[1,0,:2], [-1.,-1.])
        self.assertEqual(p.estimates[2,0,0], -.5)
        np.testing.assert_allclose(p.means[1], d.feed.scenarios(s["job"], raw).mean(axis=0))
        self.assertNotEqual(p.means[1,0], d.feed.scenarios(s["job"], p.estimates[1]).mean(axis=0)[0])

    def test_change_and_remove_future(self):
        saved = []
        prepare = d.prepare

        def freeze(s):
            saved.append(prepare(s))
            return saved[-1]

        def events(values):
            start = len(saved)
            yield "signal", example()
            self.assertEqual(len(saved), start+1)
            yield "close", close(values)

        with patch.object(d, "prepare", side_effect=freeze):
            a, = d.collect(events((.1,.2,.3)))
            b, = d.collect(events((.8,.2,None)))
            with self.assertRaisesRegex(ValueError, "CLOSE_ORDER"):
                list(d.collect([("signal", example())]))
        for later in saved[1:]:
            np.testing.assert_array_equal(saved[0].estimates, later.estimates)
            np.testing.assert_array_equal(saved[0].means, later.means)
        self.assertEqual(a["rank"]["status"], "OK")
        self.assertEqual(b["rank"]["status"], "INCOMPLETE")

    def test_cash_still_has_cost(self):
        s = example()
        s["job"].update(ready=False, keys=(), history=[])
        s["nodes"] = None
        z = close(())
        z["books"]["B"].update(multiplier=.9999, nav=99990.)
        with patch.object(d.feed, "scenarios", side_effect=AssertionError), patch.object(
                d.feed, "historical", side_effect=AssertionError):
            r = d.finish(d.prepare(s), z)
        self.assertNotIn("scores", r)
        self.assertLess(r["log_gap"], 0.)

    def test_bad_key_or_value(self):
        z = close((0.,.1,.2))
        z["end"] = "2001-03-30"
        with self.assertRaisesRegex(ValueError, "CLOSE_DATE"):
            d.finish(d.prepare(example()), z)
        wrong = example()
        wrong["nodes"][0][1] = float("nan")
        with self.assertRaisesRegex(ValueError, "NODES"):
            d.prepare(wrong)


class Measures(unittest.TestCase):
    def test_manual_loss_both_sides(self):
        s = example()
        prepared = d.prepare(s)
        assert prepared.estimates is not None
        values = (0.,0.,-.6)
        row = d.finish(prepared, close(values))
        for name, result in row["scores"].items():
            w = prepared.weights[name]
            for i, predictions in enumerate(prepared.estimates):
                for j, p in enumerate(d.LEVELS):
                    errors = [v-q[j] for v,q in zip(values,predictions)]
                    expected = sum(a*(p*u if u>=0 else (p-1)*u)
                                   for a,u in zip(w,errors)) / sum(w)
                    self.assertAlmostEqual(result["loss"][i,j], expected)
        self.assertAlmostEqual(row["scores"]["H"]["hits"][1,4], 1.)

    def test_unknown_not_zero_and_weight(self):
        p = d.prepare(example())
        row = d.finish(p, close((0.,None,None)))
        self.assertEqual(row["observed"], 1)
        self.assertEqual(row["scores"]["H"]["status"], "UNKNOWN")
        self.assertNotIn("loss", row["scores"]["H"])
        self.assertEqual(row["scores"]["B"]["missing_share"], .5)
        self.assertAlmostEqual(row["scores"]["EQUAL"]["missing_share"], 2/3)
        np.testing.assert_allclose(row["scores"]["B"]["loss"], row["scores"]["EQUAL"]["loss"])
        all_lost = d.finish(p, close((None,None,None)))
        self.assertTrue(all(v["status"]=="UNKNOWN" for v in all_lost["scores"].values()))
        no_stock = d.compare(p.estimates, np.zeros(3), np.ones(3,bool), np.zeros(3))
        self.assertIsNone(no_stock["missing_share"])
        self.assertEqual(no_stock["status"], "UNKNOWN")

    def test_half_and_tie(self):
        forecasts = np.array([[[0.]*9], [[.8]*9], [[.4]*9]])
        for actual, expected in ((.1,.05),(.4,.2),(.8,0.),(-.2,0.)):
            result = d.compare(forecasts, np.array([actual]), np.array([True]), np.array([1.]))
            np.testing.assert_allclose(result["saving"], expected, atol=1e-15)
            if actual == .4:
                np.testing.assert_array_equal(result["hits"][2], np.ones(9))
                np.testing.assert_array_equal(result["loss"][2], np.zeros(9))

    def test_equal_ranks(self):
        y = np.array([2.,3.,1.,4.])
        forecasts = np.array([[1.,1.,2.,3.], -y])
        result = d.rank_stats(forecasts, y, np.ones(4,bool))
        expected = np.corrcoef([1.5,1.5,3,4],y)[0,1]
        np.testing.assert_allclose(result["rho"], [expected, -1.])
        self.assertEqual(result["ties"], [True,False,False])
        forecasts[0] = 0.
        const = d.rank_stats(forecasts, y, np.ones(4,bool))
        self.assertEqual(const["status"], "CONSTANT")
        self.assertNotIn("rho", const)
        self.assertEqual(const["constant"], [True,False,False])
