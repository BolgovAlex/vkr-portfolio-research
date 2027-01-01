"""Крайняя цена, перенос кассы и запрет отрицательного остатка"""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r163 import feed


class TestCash(unittest.TestCase):
    def test_buy_only(self):
        for f in feed.FEES:
            q = feed.buy_only((0,), 0, (0.08,), f)
            s = 0.001
            expected = 1 / (1 + 0.08 * (s + f / 10000 * (1 + s)))
            self.assertAlmostEqual(q["A"], expected, places=13)
            for c, e, w in (((0,), 0, (0.08,)), ((), 0.55, ())):
                p = feed.buy_only(c, e, w, f)
                old = feed.old.point(c, e, w, f, feed.HOT if not e else feed.BASE)
                for k, v in p.items():
                    self.assertAlmostEqual(v, old[k], places=13)
            mixed = feed.buy_only((0.07, 0.12), 0.3, (0.08, 0.03), f)
            self.assertAlmostEqual(
                0.51 + mixed["proceeds"] - mixed["payment"],
                mixed["A"] * 0.89,
                places=13,
            )

    def test_funding(self):
        x = dict(cash=0.25, points={(10, feed.HOT): dict(payment=0.49, proceeds=0.5)})
        self.assertAlmostEqual(feed.demand(x, 10, feed.HOT, 50), -0.01)
        self.assertTrue(feed.funded(1, 50))
        self.assertFalse(feed.funded(1 + 3 * feed.EPS, 50))
        self.assertTrue(feed.funded(1e6, 0))
        with self.assertRaises(ValueError):
            feed.funded(-1, 75)

    def test_path(self):
        e = dict(
            G=1.1,
            points={(10, feed.BASE): dict(A=0.999), (10, feed.HOT): dict(A=0.998)},
        )
        rows = [dict(books=dict(H=e))] * 2
        steps = list(feed.steps(rows, "H", 10, (0,)))
        self.assertEqual(steps[0][0], 1)
        self.assertAlmostEqual(steps[1][0], 0.998 * 1.1)
        with self.assertRaises(ValueError):
            list(feed.steps(rows, "H", 10, (1, 1)))


if __name__ == "__main__":
    unittest.main()
