"""Синтетические проверки решений на границе расчетов"""

from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r148 import feed


def sample(n=16):
    return dict(c=(Q(0),) * n, e=Q(0), due=Q(0), remaining=Q(3, 4))


class Liquidity(unittest.TestCase):
    def test_plateau(self):
        row = sample()
        row["e"] = Q(1)
        a = (Q(49, 1000),) * 16
        self.assertEqual(feed.solve(row, a, 0)["stock"], 0)
        p = feed.solve(row, a, 50)
        self.assertEqual(p["stock"], Q(999, 2002))
        self.assertEqual(p["high"], p["stock"] / 16)
        self.assertEqual(p["free"], 0)
        self.assertEqual(feed.solve(row, a, 100)["q"], a)

    def test_cash_before_sales(self):
        row = sample(8)
        row.update(c=(Q(1, 10),) * 4 + (Q(0),) * 4, e=Q(55, 100))
        p = feed.solve(row, (Q(7, 100),) * 8, 0)
        self.assertEqual(p["stock"], Q(28, 100) + Q(50, 1001))
        self.assertEqual(p["q"][:4], (Q(7, 100),) * 4)
        self.assertEqual(p["free"], 0)

    def test_both_dates(self):
        row = sample()
        a = (Q(48, 1000),) * 16
        row["due"] = Q(9, 10)
        before = feed.solve(row, a, 0)
        self.assertEqual(before["margins"][0], 0)
        row.update(due=Q(0), remaining=Q(9, 10))
        after = feed.solve(row, a, 0)
        self.assertEqual(after["margins"][1], 0)
        self.assertGreater(before["stock"], after["stock"])
        self.assertLess(feed.solve(row, a, 0, 100)["stock"], after["stock"])

    def test_zero_and_stop(self):
        row = sample(0)
        row.update(e=Q(1), remaining=Q(999, 1000))
        self.assertEqual(feed.solve(row, (), 0)["stock"], 0)
        row["remaining"] += Q(1, 10**18)
        self.assertIsNone(feed.solve(row, (), 100))

    def test_initial_limits(self):
        with self.assertRaises(ValueError):
            feed.solve(sample(10), (Q(8, 100),) * 10, 0)
        with self.assertRaises(ValueError):
            feed.solve(sample(2), (Q(15, 100), Q(1, 100)), 100)

    def test_signal(self):
        order = []

        def events(*args, **kwargs):
            yield "signal", dict(job=dict(day="a", end="b"))
            if not kwargs["with_close"]:
                return
            order.append("close")
            yield "close", dict(day="a", end="b", actual=())

        def decision(src):
            order.append("choice")
            return {}

        with (
            patch.object(feed, "DAYS", ("a", "b")),
            patch.object(feed.old.archive, "events", events),
            patch.object(feed.old.accounts, "decisions", return_value=[{}]),
            patch.object(feed, "prepare", decision),
        ):
            self.assertEqual(list(feed.walk(None)), [{}])
            self.assertEqual(order, ["choice"])
            order.clear()
            self.assertEqual(list(feed.walk(None, outcomes=True)), [{"r": ()}])
        self.assertEqual(order, ["choice", "close"])


if __name__ == "__main__":
    unittest.main()
