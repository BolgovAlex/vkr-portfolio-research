"""Контроль двух баз цены и границы глубины."""

import sys
import unittest
from fractions import Fraction as Q
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r186 import feed


class TestFeed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = {r["case_id"]: r for r in feed.cases()}

    def test_arrival_and_decision(self):
        r = self.rows["AMZN-36000-BUY-100-0-1000"]
        self.assertEqual(
            (r["signal_mid_usd"], r["arrival_mid_usd"]), (Q("224.26"), Q("224.01"))
        )
        self.assertEqual(r["movement_usd"], -25)
        self.assertEqual(r["total_usd"], Q("-14.2785"))
        self.assertEqual(r["nav_change_usd"], Q("-10.7215"))

    def test_coverage(self):
        self.assertEqual(len(self.rows), 2592)
        visible = [r for r in self.rows.values() if r["scope"] == "VISIBLE_ONLY"]
        self.assertEqual(len(visible), 251)
        self.assertTrue(
            all(r["status"] == "UNKNOWN" and 0 < r["q_lo"] < r["q_hi"] for r in visible)
        )
        rejects = [r for r in self.rows.values() if r["q_lo"] == 0]
        self.assertEqual(len(rejects), 28)
        self.assertTrue(
            all(r["total_usd"] == 0 and r["total_bps_signal"] is None for r in rejects)
        )


if __name__ == "__main__":
    unittest.main()
