"""Вымышленные планы и границы годового обязательства"""

from fractions import Fraction as Q
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r145 import feed


class TestGuard(unittest.TestCase):
    def test_window(self):
        self.assertEqual(feed.floor([Q(100)]), Q(3, 4))
        self.assertEqual(feed.floor([Q(120)] + [Q(100)] * 11), Q(9, 10))
        with self.assertRaises(ValueError):
            feed.floor([Q(120)] + [Q(100)] * 12)

    def test_peak_and_exit(self):
        row = dict(x=(), c=(), e=Q(1, 2))
        d = 1 - Q(3, 20000)
        self.assertEqual(feed.protect(row, d)["status"], "FULL")
        self.assertEqual(feed.protect(row, d + Q(1, 10**18))["status"], "STOP")

    def test_exact_break(self):
        row = dict(
            x=(Q(9, 100),) * 4,
            c=(Q(3, 100), Q(6, 100), Q(7, 100), Q(8, 100)),
            e=Q(1, 20),
        )
        p = feed.point(row, Q(2, 3))
        ans = feed.protect(row, p["cash"])
        self.assertEqual(ans, dict(status="CUT", plan=p))
        self.assertLess(feed.point(row, Q(2, 3) + Q(1, 10**20))["cash"], p["cash"])

    def test_zero_allowed(self):
        row = dict(x=(Q(1, 20),), c=(Q(0),), e=Q(0))
        result = feed.protect(row, Q(1))
        self.assertEqual(result["status"], "CUT")
        self.assertEqual(result["plan"]["scale"], 0)

    def test_fees(self):
        row = dict(x=(Q(1, 10),) * 3, c=(Q(0),) * 3, e=Q(0))
        p = feed.protect(row, feed.KEEP, 10, 10)["plan"]
        self.assertEqual(p["stock"], Q(1, 4) / (Q(1001, 1000) ** 2))

    def test_decisions_first(self):
        seen = []

        def events(*args, **kwargs):
            yield "signal", dict(job=dict(day="a", end="b"))
            seen.append("close")
            yield "close", dict(day="a", end="b", actual=())

        def before(*args):
            seen.append("decision")
            return []

        with (
            patch.object(feed, "DAYS", ("a", "b")),
            patch.object(feed.previous, "events", events),
            patch.object(feed, "decisions", before),
        ):
            list(feed.walk(None))
        self.assertEqual(seen, ["decision", "close"])


if __name__ == "__main__":
    unittest.main()
