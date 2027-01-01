from pathlib import Path
import math, sys, unittest
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r158 import feed as f


class Examples(unittest.TestCase):
    def test_limit(self):
        r = (-0.01,)
        lo, hi = f.bracket(r)
        self.assertAlmostEqual(hi, 1 + math.expm1(-f.DELTA) / 0.01, places=12)
        self.assertLess(f.gain(r, lo), -f.DELTA)
        self.assertGreaterEqual(f.gain(r, hi), -f.DELTA)

    def test_inside_better(self):
        # Оба конца равны по среднему логарифму, середина лучше
        r = (1, -0.5)
        self.assertEqual(f.bracket(r), (0, 0))
        self.assertGreater(f.gain(r, 0.5), 0)

    def test_two_forecasts(self):
        s = dict(
            c=(0.08, 0.0),
            x=(0.0, 0.08),
            e=0.0,
            ready=True,
            H=np.array([[0.05, 0.00]]),
            B=np.array([[0.0, 0.10]]),
        )
        row = f.decide(f.line.make(s, f.RATE))
        self.assertEqual(row["lambdas"]["hist"], 0)
        self.assertGreater(row["lambdas"]["joint"], 0)
        self.assertLess(row["turn"]["joint"], row["turn"]["full"])
        self.assertTrue(
            all(
                f.gain(v, row["lambdas"]["joint"]) >= -f.DELTA
                for v in row["ratios"].values()
            )
        )

    def test_exit(self):
        row = f.decide(
            f.line.make(dict(c=(), x=(), e=0.3, ready=False, H=None, B=None), f.RATE)
        )
        self.assertEqual(set(row["turn"].values()), {0.3})
        self.assertEqual(row["lambdas"]["joint"], 0)

    def test_missing(self):
        s = dict(
            c=(0.0,),
            x=(0.08,),
            e=0.0,
            ready=True,
            H=np.array([[0.05]]),
            B=np.array([[0.1]]),
        )
        row = f.decide(f.line.make(s, f.RATE))
        self.assertIsNone(f.mark(f.package(row, "joint"), (None,))["growth"])


if __name__ == "__main__":
    unittest.main()
