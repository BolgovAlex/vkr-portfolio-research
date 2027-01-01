"""Общий вход до отбора портфелей"""

from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r177 import feed
from r176.acceptance import app


class TestFeed(unittest.TestCase):
    def test_domain(self):
        self.assertEqual(len(list(feed.cases())), 32)
        for k in (40, 80):
            for bp in (0, 100):
                early, late = [feed.example(k, t, bp, "near") for t in (True, False)]
                self.assertEqual(early.nav, late.nav)
                self.assertEqual(early.cash - late.cash, 23976 * feed.UNIT)
                self.assertGreaterEqual(early.max_count, late.max_count)
                for t, ctx in ((True, early), (False, late)):
                    control = app.run(feed.prev.first(k), t, bp)
                    self.assertEqual(
                        tuple(r["filled"] for r in control["buys"]), feed.control(ctx)
                    )
                    self.assertEqual(
                        feed.grouped(feed.split(ctx, feed.grouped(feed.control(ctx)))),
                        feed.grouped(feed.control(ctx)),
                    )
                    self.assertLessEqual(sum(1 for _ in feed.pairs(ctx)), 25760)

    def test_amounts(self):
        ctx = feed.example(*feed.PRIMARY)
        for col in ("H", "B"):
            self.assertEqual(sum(feed.wealth(ctx, (0, 0), col)), 12 * ctx.nav)
            h, b = feed.FORECASTS["near"]
            mu = h if col == "H" else b
            expected = ctx.nav - 2 * ctx.loss + sum(mu[1:]) * (feed.MARK // 10000)
            self.assertEqual(sum(feed.wealth(ctx, (1, 1), col)), 12 * expected)
        self.assertEqual(feed.split(ctx, (3, 1)), (2, 1, 1, 0))
        for bad in ((-1, 0), (0, 160), (161, 0), (True, 0), (160, 159)):
            with self.assertRaises(ValueError):
                feed.split(ctx, bad)

    def test_risk_contract(self):
        with patch.object(feed.prev.old, "laws", return_value=((0,) * 40, (0,) * 40)):
            with self.assertRaises(ValueError):
                feed.example(*feed.PRIMARY)


if __name__ == "__main__":
    unittest.main()
