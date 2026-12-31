"""Синтетические проверки замороженной позиции и пустого действия"""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r139 import feed


class TestCandidate(unittest.TestCase):
    def test_limit_on_unpriced_holding(self):
        s = feed.candidate(("0.099999", 0), 0, ("0.099999", "0.05"), (None, 100))
        self.assertEqual(s["before"], (None, 0))
        self.assertEqual(s["target"], (None, 4))
        self.assertEqual(feed.decide(s, "lock"), (0, 4))
        self.assertIsNone(feed.decide(s, "skip"))
        self.assertFalse(feed.checks(dict(s, target=(None, 5)))["individual"])

    def test_zero_and_refusal(self):
        s = feed.candidate((0, 0), 0, (0.05, 0), (None, 10))
        self.assertEqual(feed.decide(s, "skip"), (0, 0))
        self.assertIsNone(feed.decide(s, "complete"))
        s = feed.candidate((0.04, 0), 0, (0, 0.02), (None, 20))
        self.assertFalse(feed.checks(s)["frozen"])
        self.assertTrue(feed.checks(s)["individual"])
        self.assertIsNone(feed.decide(s, "lock"))

    def test_timing(self):
        s = feed.candidate((0.08, 0), 0.9, (0.08, 0.08), (100, 100))
        self.assertEqual(feed.decide(s, "complete"), (0, 19))
        with self.assertRaises(ValueError):
            feed.candidate((0.1,), 0.90000001, (0,), (None,))


if __name__ == "__main__":
    unittest.main()
