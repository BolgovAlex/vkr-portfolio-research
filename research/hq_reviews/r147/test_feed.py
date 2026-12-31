"""Искусственные примеры равных и разных целей, комиссий и границы времени"""

from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r147 import feed


def sample(x=None):
    if x is None:
        x = (Q(95, 1000),) * 6 + (Q(55, 1000),) * 3
    return dict(c=(Q(0),) * len(x), e=Q(0), x=x, due=Q(0), remaining=Q(3, 4))


class Clip(unittest.TestCase):
    def test_strict_advantage(self):
        row = sample()
        plans = feed.pair(row)
        top = plans["clip"]
        self.assertGreater(top["stock"], plans["ray"]["stock"])
        self.assertEqual(top["q"][-1], row["x"][-1])
        self.assertEqual(top["margins"][1], 0)
        self.assertEqual(
            top["high"],
            (Q(1, 4) - 3 * row["x"][-1] * Q(1007, 4000))
            / (6 * Q(1007, 4000) + Q(2997, 4000)),
        )

    def test_equal(self):
        row = sample((Q(97, 1000),) * 8)
        row["c"] = (Q(94, 1000),) * 4 + (Q(0),) * 4
        row["due"] = Q(91, 100)
        result = feed.pair(row)
        self.assertEqual(result["clip"], result["ray"])
        self.assertEqual(result["clip"]["margins"][0], 0)

    def test_sale_and_buy(self):
        row = sample()
        row["c"] = (Q(11, 100), Q(7, 100)) + (Q(0),) * 7
        row["e"] = Q(1, 10)
        pair = feed.pair(row, 100)
        p = pair["clip"]
        self.assertGreater(p["sells"], row["e"])
        self.assertEqual(
            p["cost"], Q(1101, 100000) * p["buys"] + Q(1099, 100000) * p["sells"]
        )
        self.assertEqual(min(p["margins"]), 0)

    def test_cash_and_stop(self):
        row = sample(())
        self.assertEqual(feed.pair(row)["clip"]["stock"], 0)
        row.update(remaining=Q(1), e=Q(1, 10))
        self.assertIsNone(feed.pair(row)["clip"])

    def test_no_certificate(self):
        row = sample((Q(1, 1000),) * 376)
        with self.assertRaises(ValueError):
            feed.ceiling(row, row["x"])

    def test_signal(self):
        order = []

        def events(*args, **kwargs):
            yield "signal", dict(job=dict(day="a", end="b"))
            order.append("close")
            yield "close", dict(day="a", end="b", actual=())

        def decision(src):
            order.append("choice")
            return {}

        with (
            patch.object(feed, "DAYS", ("a", "b")),
            patch.object(feed.archive, "events", events),
            patch.object(feed.accounts, "decisions", return_value=[{}]),
            patch.object(feed, "prepare", decision),
        ):
            list(feed.walk(None))
        self.assertEqual(order, ["choice", "close"])


if __name__ == "__main__":
    unittest.main()
