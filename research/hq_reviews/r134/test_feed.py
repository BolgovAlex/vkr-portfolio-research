"""Синтетические проверки контракта штаба"""

from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r134 import baseline, feed


def synthetic():
    job = dict(day=feed.DAYS[0], end=feed.DAYS[1], ready=False, keys=(), links={})
    orders = {
        b: dict(
            x=(), nav=100000.0, turnover=0.0, fee=0.0, exit=0.0, prior="STRICT", gap=0.0
        )
        for b in feed.BOOKS
    }
    return job, orders, None


class TestSignal(unittest.TestCase):
    def test_cost(self):
        j, o, n = synthetic()
        o["B"]["fee"] = 0.001
        with self.assertRaisesRegex(ValueError, "B fee"):
            feed.snapshot(j, o, n, {b: (100000.0, {}) for b in feed.BOOKS})

    def test_prefix(self):
        with (
            patch.object(feed.archive, "records", return_value=iter([synthetic()])),
            patch.object(
                feed.archive, "outcomes", side_effect=AssertionError("future")
            ),
        ):
            rows = list(feed.signals(None, through=feed.DAYS[0]))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["books"]["M"]["c"], ())

    def test_causality(self):
        def outcomes():
            raise ValueError("future")
            yield

        with (
            patch.object(feed.archive, "records", return_value=iter([synthetic()])),
            patch.object(feed.archive, "outcomes", return_value=outcomes()),
        ):
            events = feed.events(None, with_close=True, through=feed.DAYS[0])
            self.assertEqual(next(events)[0], "signal")
            with self.assertRaisesRegex(ValueError, "future"):
                next(events)

    def test_changed_calendar(self):
        bad = dict(start="1996-11-29", day=feed.DAYS[1])
        with (
            patch.object(feed.archive, "records", return_value=iter([synthetic()])),
            patch.object(feed.archive, "outcomes", return_value=iter([bad])),
        ):
            events = feed.events(None, with_close=True, through=feed.DAYS[0])
            next(events)
            with self.assertRaisesRegex(ValueError, "календарь"):
                next(events)

    def test_annual_relative(self):
        self.assertAlmostEqual(baseline.effect(1.005**2, 1, 24), 50.0)
        self.assertEqual(baseline.effect(2, 2, 12), 0.0)


if __name__ == "__main__":
    unittest.main()
