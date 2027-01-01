"""Синтетические проверки цены, объема и кассы"""

from pathlib import Path
import math
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r164 import feed


class TestStages(unittest.TestCase):
    def test_forced_sale(self):
        w = (0.09,) * 7
        item = dict(c=(0.0,) * 7, e=0.85, fee=0.0, x=w)
        entry, v = feed.decision(item)
        self.assertTrue(entry["delayed"])
        s = 0.001
        A = (1 - 0.85 * feed.FEE + s * 0.15) / (
            1 + 0.63 * (feed.FEE + s * (1 + feed.FEE))
        )
        p = entry["plans"][10]["split"]
        self.assertAlmostEqual(p["A"], A, places=13)
        self.assertAlmostEqual(p["first"], 0.15, places=13)
        trial = feed.close(entry, v, [0.02] * 7)
        self.assertAlmostEqual(
            feed.value(trial, 10, "split", 10), A * (1 + 0.63 * 0.02), places=13
        )
        self.assertAlmostEqual(
            feed.value(trial, 10, "split", 0) - feed.value(trial, 10, "split", 10),
            s * p["D"],
            places=13,
        )
        with self.assertRaises(ValueError):
            feed.value(trial, 10, "split", 11)
        with self.assertRaises(ValueError):
            feed.close(entry, v, [None] * 7)

    def test_no_delay(self):
        for item in (
            dict(c=(), e=0.63, x=(), fee=0.0),
            dict(c=(0.0,), e=0.0, x=(0.09,), fee=0.0),
        ):
            e, v = feed.decision(item)
            self.assertFalse(e["delayed"])
            full = feed.close(e, v, [0.05] * len(item["x"]))
            for bp in feed.BPS:
                self.assertAlmostEqual(feed.contrast(full, bp, "cut", bp), 0.0)
                self.assertEqual(full["plans"][bp]["wait"]["D"], 0.0)


if __name__ == "__main__":
    unittest.main()
