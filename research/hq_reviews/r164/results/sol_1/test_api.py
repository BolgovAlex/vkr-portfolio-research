from math import fsum, nextafter
import unittest

from api import _comparison, _price_root, _summaries, attribution, feed, sign
from run import example


def delayed_trial():
    signal, vectors = feed.decision({
        "c": (0.25, 0.04, 0.0), "e": 0.65, "x": (0.10, 0.10, 0.10), "fee": 0.0,
    })
    return feed.close(signal, vectors, (0.0, 0.0015, 0.0015))


class AttributionTests(unittest.TestCase):
    def test_components_and_price_reversal(self):
        entry = delayed_trial()
        free, worst, parts = _comparison(entry, 10)
        self.assertAlmostEqual(free, fsum(parts), places=13)
        self.assertAlmostEqual(worst, fsum(parts[:3]), places=13)
        self.assertGreater(free, feed.EPS)
        self.assertLess(worst, -feed.EPS)
        self.assertGreater(parts[0], 0)
        self.assertLess(parts[1], 0)
        self.assertLess(parts[2], 0)
        self.assertGreater(parts[3], 0)

        row = {"books": dict.fromkeys(feed.BOOKS, entry)}
        counts = attribution((row,))
        h = counts["H"]["10"]
        self.assertEqual(h, {
            "delayed": 1, "free": {"positive": 1, "zero": 0, "negative": 0},
            "worst": {"positive": 0, "zero": 0, "negative": 1}, "lost_positive": 1,
        })
        result, subset, components = _summaries((row,), detail=True)
        self.assertEqual(result, counts)
        self.assertEqual(subset["H"]["10"], h)
        self.assertEqual(components["H"]["10"]["refund"]["positive"], 1)

    def test_break_even_and_equality_band(self):
        entry = delayed_trial()
        free, _, _ = _comparison(entry, 10)
        root = _price_root(free, entry["plans"][10]["split"]["D"])
        self.assertAlmostEqual(root, example()[3])
        self.assertTrue(0 < root < 10)
        self.assertEqual(sign(feed.value(entry, 10, "split", root) - entry["cut_net"]), "zero")
        self.assertEqual(sign(feed.EPS), "zero")
        self.assertEqual(sign(-feed.EPS), "zero")
        self.assertEqual(sign(nextafter(feed.EPS, 1)), "positive")

    def test_zero_deferred_purchase_is_price_invariant(self):
        signal, vectors = feed.decision({"c": (0.0,), "e": 0.0, "x": (0.10,), "fee": 0.0})
        marked = feed.close(signal, vectors, (0.1,))
        free, worst, parts = _comparison(marked, 100)
        self.assertFalse(marked["delayed"])
        self.assertEqual(marked["plans"][100]["split"]["D"], 0)
        self.assertEqual(free, worst)
        self.assertEqual(sign(free), "zero")
        self.assertEqual(parts[3], 0)
        self.assertIsNone(_price_root(free, 0))

    def test_contradictory_attribution_stops(self):
        entry = delayed_trial()
        with self.assertRaisesRegex(ValueError, "Тождество"):
            _comparison(dict(entry, R=entry["R"] + 0.0001), 10)
