from math import fsum, log
import unittest
from unittest.mock import patch

from api import CALENDAR, at_price, both_prices, classify, feed, growth
from run import calculate, section


def synthetic(change, delayed=True):
    signal = dict(c=(0.0,) * 7, e=0.85 if delayed else 0.0, fee=0.0, x=(0.09,) * 7)
    plan, vectors = feed.decision(signal)
    return feed.close(plan, vectors, (change,) * 7)


class TestGrowth(unittest.TestCase):
    def test_return_and_wait_reversal(self):
        entry = synthetic(-0.5)
        free, limit = both_prices(entry, 10)
        p = entry["plans"][10]
        self.assertGreater(p["split"]["A"], p["wait"]["A"])
        self.assertGreater(limit.split, limit.wait)
        self.assertLess(free.split, free.wait)
        self.assertLess(limit.cut_difference, -feed.EPS)
        self.assertAlmostEqual(free.split - limit.split, 0.001 * p["split"]["D"], places=14)
        self.assertAlmostEqual(free.wait - limit.wait, 0.001 * p["wait"]["D"], places=14)
        full = feed.value(entry, 0, "split", 0)
        for marks in (free, limit):
            self.assertAlmostEqual(marks.logs["cut"],
                                   log(marks.split / full) + log(full / marks.cut), places=14)
            self.assertAlmostEqual(marks.logs["wait"],
                                   log(marks.split / full) + log(full / marks.wait), places=14)
        with self.assertRaises(ValueError):
            at_price(entry, 10, 11)

    def test_s01_exact_thresholds_and_insufficient_support(self):
        d = feed.DELTA

        def status(mean, low, high, support=(100, 8, 8)):
            return classify(dict(mean=mean, low=low, high=high, support=support))

        self.assertEqual(status(d, d / 2, 2 * d), "ADVANTAGE")
        self.assertEqual(status(-d, -2 * d, -d / 2), "CONTROL_ADVANTAGE")
        self.assertEqual(status(d, 0, 2 * d), "INCONCLUSIVE")
        self.assertEqual(status(0, -d / 2, d), "INCONCLUSIVE")
        self.assertEqual(status(0, -d, d / 2), "INCONCLUSIVE")
        self.assertEqual(status(0, -d / 2, d / 2), "CLOSE")
        self.assertEqual(status(d, d / 2, 2 * d, (20, 4, 6)), "UNKNOWN")

    def test_zero_pairs_have_no_support_for_interval(self):
        n = len(CALENDAR)
        band = feed.interval((0.0,) * n, 6)
        self.assertEqual(band["n"], n)
        self.assertEqual(band["support"], (0, 0, 0))
        self.assertEqual(classify(band), "UNKNOWN")

    def test_full_calendar_and_sign_counts(self):
        good, bad, neutral = (synthetic(0.12), synthetic(-0.5), synthetic(0.02, False))
        rows = [
            {"day": day, "end": end,
             "books": dict.fromkeys(feed.BOOKS, good if i < 9 else bad if i < 16 else neutral)}
            for i, (day, end) in enumerate(CALENDAR)
        ]
        seen = set()

        def interval(values, block):
            self.assertEqual(len(values), 270)
            self.assertGreaterEqual(sum(v == 0.0 for v in values), 254)
            self.assertTrue(all(v is not None for v in values))
            seen.add(block)
            count = sum(abs(v) > feed.EPS for v in values)
            return dict(n=len(values), mean=fsum(values) / len(values),
                        low=-feed.DELTA, high=feed.DELTA, support=(count,) * 3)

        with patch("api.feed.interval", side_effect=interval):
            result = growth(rows)
        self.assertEqual(seen, {3, 6, 12})
        self.assertEqual(set(result), set("HBME"))
        for book in feed.BOOKS:
            self.assertEqual(set(result[book]), {"0", "10", "25", "50", "100"})
            p = result[book]["10"]
            self.assertEqual(set(p), {"delayed", "cut", "wait", "positive", "negative",
                                      "cheaper_wait_wins"})
            self.assertEqual((p["delayed"], p["positive"], p["negative"]), (16, 9, 7))
            self.assertEqual(p["cheaper_wait_wins"], 7)
        with patch("run.feed.panel", return_value=rows[:-1]) as panel:
            stopped = calculate("TEST")
        self.assertTrue(panel.call_args.kwargs["with_close"])
        self.assertIsNone(stopped["result"])
        self.assertIn("UNKNOWN", section(stopped))


if __name__ == "__main__":
    unittest.main()
