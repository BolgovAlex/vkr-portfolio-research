"""Проверки на искусственных входах без доступа к архиву"""

import importlib.util
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

spec = importlib.util.spec_from_file_location(
    "coverage114", Path(__file__).with_name("coverage.py")
)
u = importlib.util.module_from_spec(spec)
spec.loader.exec_module(u)


class Coverage(unittest.TestCase):
    def test_numeric(self):
        z, r = u.numeric(
            pa.array([None, "", "0", "-1", "-66", "C", ".B", "0.625", "-0.1"])
        )
        self.assertEqual(list(z), [2, 2, 1, 1, 4, 3, 3, 1, 1])
        self.assertEqual(r[z == 1].tolist(), [0, -1, 0.625, -0.1])
        self.assertTrue(np.isnan(r[z != 1]).all())
        with self.assertRaises(ValueError):
            u.numeric(pa.array(["0.15?"]))

    def test_chain(self):
        prices = np.array([[1] * 5, [1, 2, 1, 1, 0], [1] * 5])
        ret = np.array([[0.25, 0.25, -1, 0, 0.25], [-0.2, 0, 1, np.nan, 0]])
        p, q, g = u.chain(prices, ret)
        self.assertEqual(list(p.all(axis=0)), [True, False, True, False, False])
        self.assertEqual(list(q.all(axis=0)), [True, True, True, False, False])
        self.assertEqual(g[:3].tolist(), [1, 1.25, 0])
        self.assertTrue(np.isnan(g[3:]).all())
        self.assertEqual(u.prefix_loss(p).tolist(), [0, 2, 0, 1, 2])

    def test_lookback(self):
        p = np.ones((253, 4), int)
        p[0, 3] = 2
        v = np.array([1, 1, -1, 3])
        hist = dict(p=np.array([60, 59, 61, 72]), q=np.array([60, 60, 61, 72]))
        rows, groups = u.before(70, "s", "m", p, v, hist)
        self.assertEqual(
            [rows[0][k] for k in ("full", "p60", "q60", "p72")], [2, 1, 2, ""]
        )
        self.assertNotIn("p72", groups)
        self.assertEqual(list(np.flatnonzero(groups["all"])), [0, 1])
        self.assertEqual(
            u.extend(hist["p"], np.array([False, True, False, False])).tolist(),
            [0, 60, 0, 0],
        )

    def test_gap(self):
        p = np.array([[1, 1], [2, 0], [2, 4]])
        z = np.array([[1, 0], [1, 1]])
        strict, q, _ = u.chain(p, np.where(z == 1, 0, np.nan))
        hist = {"p": np.array([60, 72]), "q": np.array([60, 72])}
        data = u.gaps(
            p,
            z,
            strict,
            q,
            np.array([[0, 1], [1, 1]]),
            np.array([3, -1]),
            hist,
            72,
            np.array([True, True]),
        )
        self.assertIn(("quote", "in", "numeric", 2, 0, 0, 0, 2, 1, 1, 0, 0), data)
        self.assertIn(("blank", "unknown", "numeric", 2, 2, 1, 0, 1, 1, 1, 1, 1), data)
        data = u.gaps(
            p, z, strict, q, p[:0], np.array([3, -1]), hist, 72, np.array([True, True])
        )
        self.assertTrue(all(k[7] == "none" for k in data))

    def test_grid(self):
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "test.parquet"
            t = pa.table(
                dict(
                    day=pa.array([0, 1, 2], pa.int16()),
                    key=pa.array([1, 1, 2], pa.int32()),
                    kind=["10", "12", None],
                    venue=["1", "3", "2"],
                    prc=["12", "-1", None],
                    ret=[None, "A", "0.0"],
                )
            )
            pq.write_table(t, f)
            _, p, status, _, v = u.grid(f, range(3), [0, 1, 2])
            self.assertEqual(p.tolist(), [[1, 0], [2, 0], [0, 4]])
            self.assertEqual(v.tolist(), [[1, 0], [-2, 0], [0, -1]])
            self.assertEqual(status.tolist(), [[2, 0], [3, 0], [0, 1]])
            with self.assertRaisesRegex(ValueError, "сессии"):
                u.grid(f, range(4), [0, 1, 2])
            pq.write_table(pa.concat_tables([t, t.slice(1, 1)]), f)
            with self.assertRaisesRegex(ValueError, "повтор"):
                u.grid(f, range(3), [0, 1, 2])

    def test_prefix(self):
        prices = np.ones((80, 2), dtype=int)
        returns = np.zeros_like(prices, dtype=float)
        prices[0, 0] = 2
        prices[73:, 1] = 0
        u.prefix_review(
            prices,
            returns,
            list(range(80)),
            np.ones(2),
            72,
            {"p": np.array([71, 72]), "q": np.array([72, 72])},
            np.array([False, True]),
        )
