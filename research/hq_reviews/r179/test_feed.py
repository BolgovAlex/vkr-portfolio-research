import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r179 import feed


class TestArchive(unittest.TestCase):
    def test_calendar(self):
        periods = list(feed.cases())
        self.assertEqual(len(periods), 36)
        self.assertEqual(sum(len(x.snap.positions) for x in periods), 666)
        self.assertEqual(sum(len(x.trades) for x in periods), 431)
        for book in feed.BOOKS:
            path = [p for p in periods if p.book == book]
            self.assertEqual(sum(len(p.days) for p in path), 252)
            self.assertEqual(path[0].snap.opening.nav, 100000)
            self.assertEqual(path[-1].closing.date, feed.END)
            for x, y in zip(path, path[1:]):
                self.assertEqual(x.closing, y.snap.opening)

    def test_signal(self):
        with (
            patch.object(feed, "_load", side_effect=AssertionError),
            patch.object(feed, "_read", wraps=feed._read) as read,
        ):
            snap = feed.snapshot("H", feed.SIGNALS[0])
            self.assertEqual(
                [(c.args[1], c.args[-1]) for c in read.call_args_list],
                [("daily", snap.signal), ("signals", snap.signal)],
            )
        self.assertEqual(snap, feed.period("H", snap.signal).snap)
        self.assertFalse(hasattr(snap, "trades"))
        with self.assertRaises(ValueError):
            feed.snapshot("B", feed.END)

    def test_no_fill(self):
        rejected = [x for p in feed.cases() for x in p.trades if not x.fill]
        self.assertEqual(len(rejected), 22)
        self.assertTrue(all(x.price is None and x.fee == 0 for x in rejected))


if __name__ == "__main__":
    unittest.main()
