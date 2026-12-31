from pathlib import Path
from math import fsum
import sys, unittest
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r154 import feed as f


class Cases(unittest.TestCase):
    def test_partial_tie(self):
        caps = (0.05, 0.10, 0.03, 0.02)
        p = f.allocate(caps, 0.105, (1.0, 1.0, 2.0, -3.0))
        np.testing.assert_allclose(p, (0.025, 0.05, 0.03, 0.0))
        self.assertEqual(f.allocate(caps, 0.1, (0.0,) * 4), f.allocate(caps, 0.1))

    def test_budget(self):
        with self.assertRaises(ValueError):
            f.allocate((0.1,), 0.11)
        self.assertEqual(f.allocate((0.1, 0.2), 0.0), (0.0, 0.0))
        self.assertEqual(f.allocate((), 0.0, ()), ())

    def test_common_exposure(self):
        env = f.envelope((0.0,) * 10, 0.78)
        p = np.array([[0.2, -0.1] + [0.0] * 8])
        row = f.decide(env, dict(H=p, B=-p))
        self.assertGreater(row["p"]["H"][0], row["p"]["B"][0])
        self.assertAlmostEqual(env["budget"] * 1.001, 0.22)
        for k in f.RULES:
            self.assertAlmostEqual(fsum(row["x"][k]), env["budget"])

    def test_full_money(self):
        env = f.envelope((0.0,) * 10, 0.78, 100)
        p = np.array([[0.2, -0.1] + [0.0] * 8])
        row = f.decide(env, dict(H=p, B=-p))
        self.assertEqual(row["p"]["H"], row["p"]["B"])
        self.assertAlmostEqual(fsum(row["x"]["U"]), 0.8 * env["A"])

    def test_exit(self):
        row = f.decide(f.envelope((), 0.6), {})
        self.assertAlmostEqual(row["A"], 1 - 0.6 * 0.001)
        self.assertEqual(row["p"]["H"], ())

    def test_slip(self):
        env = f.envelope((0.2,) + (0.0,) * 8, 0.64, 0, 100)
        self.assertAlmostEqual(env["budget"] * 1.01 * 1.001, 0.16)
        self.assertAlmostEqual(1 - env["b"], 0.99 * 0.999)
        with self.assertRaises(ValueError):
            f.envelope((0.0,) * 10, 0.78, 25, 10)


if __name__ == "__main__":
    unittest.main()
