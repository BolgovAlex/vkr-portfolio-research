import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from math import fsum
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r136 import feed as f


class Geometry(unittest.TestCase):
    def test_example(self):
        s = f.make(
            dict(
                c=(0.08, 0.02),
                x=(0.02, 0.08),
                e=0.0,
                ready=True,
                H=np.array([[0, 0.012]]),
                B=np.array([[0.008, 0]]),
            ),
            f.BASE,
        )
        self.assertAlmostEqual(s["dh"], np.log(1.00084 / 1.00024))
        self.assertAlmostEqual(s["db"], np.log(1.00004 / 1.00064))
        self.assertAlmostEqual(s["lambdas"]["robust"], 0.4999500219873281)
        w = s["weights"]["robust"]
        self.assertAlmostEqual(1e5 * f.turnover(s["c"], s["e"], w), 5999.40, places=2)
        self.assertAlmostEqual(1e5 * (w[1] - 0.02), 2999.70, places=2)
        self.assertAlmostEqual(1e5 * (0.08 - w[0]), 2999.70, places=2)

    def test_scale_and_segment(self):
        for t in f.RATES:
            for c, x in [
                ((0.18, 0.03, 0.0), (0.08, 0.02, 0.1)),
                ((0.0, 0.01, 0.07), (0.09, 0.08, 0.01)),
                ((0.05, 0.05), (0.09, 0.01)),
                ((0.04,), (0.07,)),
                ((), ()),
                ((0.1,) * 9, (0.1,) * 9),
            ]:
                e = 0.04
                d = f.ends(c, e, x, t)
                y, z = d["y"], d["z"]
                ty, tz = (f.turnover(c, e, w) for w in (y, z))
                self.assertAlmostEqual(tz - ty, 2 * min(d["P"], d["N"]))
                self.assertAlmostEqual(fsum(y), fsum(z))
                if d["a"] < 1:
                    self.assertAlmostEqual(max(fsum(z) / 0.8, max(z) / 0.1) + t * tz, 1)
                for l in (0.0, 0.25, 0.5, 0.75, 1.0):
                    w = f.blend(y, z, l)
                    tr = f.turnover(c, e, w)
                    self.assertAlmostEqual(tr, ty + l * (tz - ty))
                    self.assertLessEqual(max(w, default=0), 0.1 * (1 - t * tr) + 1e-14)
                    self.assertLessEqual(fsum(w), 0.8 * (1 - t * tr) + 1e-14)

    def test_conflict(self):
        for h, b, ratio in (
            (1, -2, 1 / 3),
            (1, -1, 0.5),
            (-1, -1, 0),
            (0, 0, 0),
            (-1e-14, 1e-14, 0.5),
            (1, 2, 1),
        ):
            self.assertAlmostEqual(f.choose(h, b)["robust"], ratio)
            self.assertEqual(f.choose(h, h)["robust"], float(h > 0))
        with self.assertRaises(ValueError):
            f.choose(np.nan, 0)

    def test_limit(self):
        r = f.ends((0.1, 0), 0, (0, 0.1), f.BASE)
        self.assertLess(r["a"], 1)
        self.assertAlmostEqual(r["z"][1], r["u"])
        self.assertEqual(f.ends((), 0.5, (), f.BASE)["z"], ())

    def test_mirror(self):
        s = dict(
            c=(0.04, 0.0),
            x=(0.0, 0.04),
            e=0.01,
            ready=True,
            H=np.array([[0, 0.1], [0.0, 0.05]]),
            B=np.array([[0.0, -0.1], [0.0, -0.02]]),
        )
        a = f.make(s, f.BASE)
        self.assertTrue(a["dh"] > 0 > a["db"])
        self.assertTrue(0 < a["lambdas"]["robust"] < 1)
        s["B"] = s["H"]
        self.assertEqual(f.make(s, f.BASE)["lambdas"]["robust"], 1)

    def test_temporal(self):
        done = []

        def events(*args, **kw):
            yield (
                "signal",
                dict(
                    job=dict(day="d", end="e", ready=False),
                    books={"H": dict(c=(), x=(), e=0.4)},
                ),
            )
            self.assertEqual(done, list(f.RATES))
            yield "close", dict(day="d", end="e", actual=())

        with patch.object(f.prior, "events", events):
            data = list(f.walk(None, lambda s: done.append(s["t"]), rates=f.RATES))
            self.assertEqual(len(data), 5)
            self.assertTrue(all(s["weights"]["full"] == () for s, plan, r in data))

    def test_bad(self):
        for args in (
            ((-1.0,), 0, (0.0,), f.BASE),
            ((), 0, (1.0,), 0),
            ((), 0, (), 0.45),
        ):
            with self.assertRaises(ValueError):
                f.ends(*args)


if __name__ == "__main__":
    unittest.main()
