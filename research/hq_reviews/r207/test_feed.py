"""Проверки общего входа до раздачи R207"""

import sys, unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r207 import feed as f, prepare


class Input(unittest.TestCase):
    def test_prefix(self):
        with (
            patch.object(f.old, "cases", side_effect=AssertionError),
            patch.object(f.old, "marks", side_effect=AssertionError),
        ):
            self.assertEqual(prepare.before(), f.signals())
            ps = f.plans()
        self.assertEqual(len(ps), 360)
        for p in ps.values():
            if p["dollars"] is not None:
                self.assertLessEqual(p["nominal2"], 200 * p["dollars"])
                self.assertLess(200 * p["dollars"], p["nominal2"] + p["mid2"])
        self.assertEqual(ps["AMZN-36000-BUY/USD10000"]["shares"], 44)
        self.assertEqual(ps["AMZN-36000-BUY/USD100000"]["shares"], 445)

    def test_limits(self):
        x = f.arrivals()["AMZN-36000-BUY"][0]
        self.assertEqual(f.quantity(44, x)["lo"], 44)
        self.assertEqual(f.quantity(445, x)["hi"], 398)
        with self.assertRaises(ValueError):
            f.quantity(10001, x)
        with self.assertRaises(ValueError):
            f.quantity(0, x)

    def test_time(self):
        with patch.object(f.old, "marks", side_effect=AssertionError):
            c = next(f.cases())
        with self.assertRaises(ValueError):
            f.combine(c, list(reversed(c["arrivals"])))
        self.assertEqual(
            sum(f.marks()[c["signal_id"]] is not None for c in f.cases()), 330
        )


if __name__ == "__main__":
    unittest.main()
