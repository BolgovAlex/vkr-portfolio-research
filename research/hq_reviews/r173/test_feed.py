"""Синтетические проверки момента выдачи и добавочного признака"""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r173 import feed, prepare


class Calibration(unittest.TestCase):
    def test_equal_day(self):
        h = [(f"{i:02}", i / 100, -i / 100, i / 200) for i in range(25)]
        pred = dict(H=0.1, B=-0.1)
        self.assertIsNone(prepare.forecast(h[:24], "23", True, pred)["fit"])
        signal = prepare.forecast(h, "24", True, pred)
        self.assertEqual(signal["n"], 24)
        self.assertEqual(signal["last"], "23")
        self.assertEqual(
            signal,
            prepare.forecast(h[:-1] + [("24", 0.0, 1.0, -2.0)], "24", True, pred),
        )
        self.assertEqual(signal, prepare.forecast(h[:-1], "24", True, pred))
        self.assertIsNone(prepare.forecast(h, "25", False, pred)["fit"])

    def test_copy(self):
        fit = prepare.predict(
            [(i / 100, 0.2 + i / 50, i / 200) for i in range(24)], 0.21, 0.62
        )
        self.assertFalse(fit["used_b"])
        self.assertEqual(fit["pred"]["CAL_H"], fit["pred"]["CAL_HB"])

    def test_extra_feature(self):
        history = [(0.0, (-1) ** i, (-1) ** i) for i in range(24)]
        fit = prepare.predict(history, 0.0, 1.0)
        self.assertFalse(fit["used_h"])
        self.assertEqual(fit["pred"]["CAL_H"], 0.0)
        self.assertEqual(fit["pred"]["CAL_HB"], 24 / 25)
        self.assertEqual(feed.choose(feed.EPS), "H")
        self.assertEqual(feed.choose(2 * feed.EPS), "B")

    def test_calendar(self):
        series = [None] * 90 + [0.01] * 180
        for k in (6, 12, 24):
            self.assertEqual(
                feed.estimate(series, k, 10000), dict(mean=100.0, low=100.0, high=100.0)
            )
        self.assertIsNone(feed.estimate([0.0] * 266 + [0.1] * 4, 12, 10000))


if __name__ == "__main__":
    unittest.main()
