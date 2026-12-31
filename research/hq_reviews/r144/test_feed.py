"""Вымышленные границы выбора и дат"""

import unittest
from unittest.mock import patch
from math import log
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r144 import feed


def cash_signal(day, end):
    return dict(
        job=dict(ready=False, keys=[], links={}, day=day, end=end),
        nodes=None,
        books={a: dict(x=(), fee=0, c=(), e=0) for a in feed.ARMS},
    )


class TestChoice(unittest.TestCase):
    def test_equal_and_fee(self):
        self.assertEqual(feed.choose(feed.EPS), "H")
        self.assertEqual(feed.choose(1.01 * feed.EPS), "B")
        p = {"B": {"A": 0.9997, "x": (0.08,)}, "H": {"A": 0.9999, "x": (0.08,)}}
        self.assertAlmostEqual(feed.expected(p, [(0.0,)]), log(0.9997 / 0.9999))
        with self.assertRaises(ValueError):
            feed.gap(p, (None,))

    def test_mix_after_log(self):
        p = {"B": {"A": 1.0, "x": (0.1,)}, "H": {"A": 1.0, "x": (0.0,)}}
        self.assertLess(feed.expected(p, [(-0.5,), (0.5,)]), 0.0)
        self.assertEqual(feed.expected(p, [(0.0,)]), 0.0)

    def test_exit_on_cash_day(self):
        row = cash_signal("s", "t")
        row["books"]["M"].update(e=0.25, fee=0.25 * feed.FEE)
        result = feed.signal(row, {"exited": 0.25})
        self.assertAlmostEqual(result["points"]["B"]["cost"], 0.25 * feed.FEE)
        self.assertEqual(result["pred"]["mix"], 0.0)

    def test_common_capital(self):
        job = dict(ready=True, keys=["x"], links={"x": "x"})
        target = dict(x=(0.1 * (1 - 0.00003),), fee=0.00003)
        p = feed.fixed(job, target, {"x": 0.3})
        self.assertAlmostEqual(p["x"][0] / p["A"], 0.1)
        self.assertAlmostEqual(p["cost"], feed.FEE * (0.3 - p["x"][0]))

    def test_time(self):
        seen = []

        def events(*args, **kwargs):
            yield "signal", cash_signal("a", "b")
            seen.append("close")
            yield (
                "close",
                dict(day="a", end="b", actual=(), books={"M": {"multiplier": 1.0}}),
            )

        choose = feed.choose

        def track(x):
            seen.append("decision")
            return choose(x)

        with (
            patch.object(feed, "DAYS", ("a", "b")),
            patch.object(feed.previous, "events", events),
            patch.object(feed, "choose", track),
        ):
            self.assertEqual(len(tuple(feed.walk(None))), 1)
        self.assertEqual(seen, ["decision"] * 4 + ["close"])


if __name__ == "__main__":
    unittest.main()
