from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from math import fsum
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r153 import feed as f, prepare


class Cases(unittest.TestCase):
    def test_forced(self):
        self.assertEqual(prepare.minimum(np.diag(np.arange(8))), (0.1,) * 8)
        self.assertEqual(prepare.minimum(np.zeros((10, 10))), (0.08,) * 10)

    def test_interior(self):
        d = np.arange(20.0, 32.0)
        expected = 0.8 * (1 / d) / fsum(1 / d)
        cov = np.diag(d)
        w = prepare.minimum(cov)
        np.testing.assert_allclose(w, expected, rtol=0, atol=1e-9)
        self.assertLessEqual(f.gap(cov, w), f.TOL)

    def test_caps_and_gap(self):
        cov = np.diag([0.0] * 8 + [1.0] * 4)
        w = prepare.minimum(cov)
        np.testing.assert_allclose(w, [0.1] * 8 + [0.0] * 4, atol=1e-10)
        self.assertGreater(f.gap(cov, [0.8 / 12] * 12), f.TOL)
        with self.assertRaises(ValueError):
            f.gap(cov, [0.1] * 9 + [0.0] * 3)

    def test_singular(self):
        z = np.arange(-7.0, 9.0)
        cov = np.outer(z, z)
        w = prepare.minimum(cov)
        self.assertLessEqual(f.change(w, z) ** 2, f.TOL)

    def test_input_order(self):
        # Решение получает только исторический блок, даже если исход отсутствует
        job = dict(
            day="d", end="e", ready=True, keys=tuple(range(8)), history=[[0.0] * 8] * 36
        )
        with (
            patch.object(f, "DAYS", ("d", "e")),
            patch.object(prepare.archive, "records", return_value=[(job, None, None)]),
            patch.object(prepare, "minimum", wraps=prepare.minimum) as qp,
        ):
            with self.assertRaisesRegex(ValueError, "Число решений"):
                prepare.build(None)
            self.assertEqual(qp.call_count, 1)

    def test_cash_exit(self):
        row = f.signal(
            dict(
                job=dict(ready=False, keys=[], day="d", end="e"),
                books={"M": dict(c=(), e=0.3)},
            ),
            [],
        )
        self.assertEqual(row["points"]["V"], row["points"]["E"])
        self.assertAlmostEqual(row["points"]["V"]["A"], 1 - 0.0003)
        self.assertIsNone(row["gap"])


if __name__ == "__main__":
    unittest.main()
