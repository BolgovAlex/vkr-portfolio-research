"""Синтетические проверки годовой границы с разными датами расчета"""

from fractions import Fraction as Q
import sys
import unittest
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r146 import feed


def sample():
    return dict(x=(Q(9, 100),) * 8, c=(Q(0),) * 8, e=Q(0), due=Q(0), remaining=Q(3, 4))


class Boundary(unittest.TestCase):
    def test_expiry(self):
        self.assertEqual(
            feed.obligations([Q(120)] + [Q(100)] * 11), (Q(9, 10), Q(3, 4))
        )
        self.assertEqual(feed.obligations([Q(120)] + [Q(100)] * 10), (Q(0), Q(9, 10)))

    def test_settlement_time(self):
        row = sample()
        p = feed.point(row, Q(1), 10, 0)
        z = feed.sale_cost(10, 0)
        row["due"] = p["cash"] + feed.surviving(row, p, 1)
        self.assertEqual(feed.tolerance(row, p, 1, z), 0)
        row.update(remaining=row["due"], due=Q(0))
        self.assertIsNone(feed.tolerance(row, p, 1, z))

    def test_exact_touch(self):
        row = sample()
        self.assertEqual(feed.size(row)["status"], "FULL")
        # Предыдущий пик повышает требование и вынуждает сократить вложения
        row["remaining"] = Q(76, 100)
        result = feed.size(row)
        self.assertEqual(result["status"], "CUT")
        p = result["plan"]
        z = feed.sale_cost(10, 0)
        self.assertEqual(feed.tolerance(row, p, 1, z), feed.SHOCK)
        self.assertLess(min(feed.slacks(row, p, 1, feed.SHOCK + Q(1, 10**18), z)), 0)
        self.assertEqual(
            feed.size(row, 1, feed.ONE)["plan"],
            feed.old.protect(row, row["remaining"], 10, 0)["plan"],
        )

    def test_no_survivors(self):
        row = sample()
        row.update(x=(Q(1, 20),), c=(Q(0),))
        p = feed.point(row, Q(1), 10, 0)
        self.assertEqual(feed.tolerance(row, p, 1, Q(1, 1000)), 1)
        row["remaining"] = Q(99, 100)
        self.assertIsNone(feed.tolerance(row, p, 1, Q(1, 1000)))
        self.assertEqual(feed.size(row)["status"], "CUT")

    def test_stop(self):
        row = sample()
        row.update(remaining=Q(1), e=Q(1, 10))
        self.assertEqual(feed.size(row)["status"], "STOP")

    def test_order(self):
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
            patch.object(feed.old.previous, "events", events),
            patch.object(feed.old, "decisions", return_value=[{}]),
            patch.object(feed, "prepare", decision),
        ):
            list(feed.walk(None))
        self.assertEqual(order, ["choice", "close"])


if __name__ == "__main__":
    unittest.main()
