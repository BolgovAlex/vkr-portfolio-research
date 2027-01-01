"""Критерий заявки, отсутствие будущего и границы глубины."""

import sys
import unittest
from pathlib import Path
from fractions import Fraction as Q

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r187 import feed
from r187.prepare import extract


class TestFeed(unittest.TestCase):
    def test_signal(self):
        sample = feed.signals()[0]
        self.assertEqual(sample["signal_id"], "AMZN-36000-BUY")
        self.assertEqual(sample["limits"][10], Q("224.57"))
        task = feed.tasks()[0]
        rows = task["orders"][0]
        self.assertEqual([r["delay_ms"] for r in rows], [0, 100, 1000])
        base = extract(rows[:1])
        self.assertEqual(extract(rows[:1] + [rows[-1] | {"spread_usd": Q(9999)}]), base)
        self.assertEqual(sample["best_usd"], base[feed.key(rows[0])]["best_usd"])

    def test_boundary(self):
        r = dict(
            shares=100, q_lo=50, q_hi=100, scope="VISIBLE_ONLY", total_bps_signal=Q(10)
        )
        self.assertEqual(feed.outcome(r), "UNKNOWN")
        self.assertEqual(feed.outcome(r | {"total_bps_signal": Q("10.00001")}), "FAIL")
        part = r | {"scope": "COMPLETE", "q_hi": 50}
        self.assertEqual(feed.outcome(part), "FAIL")
        self.assertEqual(feed.outcome(part, full=False), "PASS")
        self.assertEqual(feed.outcome(part | {"q_lo": 100, "q_hi": 100}), "PASS")
        self.assertEqual(
            feed.outcome(
                part | {"q_lo": 0, "q_hi": 0, "total_bps_signal": None}, full=False
            ),
            "FAIL",
        )

    def test_fixed(self):
        self.assertEqual(feed.all_of(["UNKNOWN", "FAIL", "PASS"]), "FAIL")
        self.assertEqual(feed.any_of(["UNKNOWN", "FAIL", "PASS"]), "PASS")
        self.assertEqual(feed.any_of(["UNKNOWN", "FAIL"]), "UNKNOWN")
        with self.assertRaises(ValueError):
            feed.all_of([])


if __name__ == "__main__":
    unittest.main()
