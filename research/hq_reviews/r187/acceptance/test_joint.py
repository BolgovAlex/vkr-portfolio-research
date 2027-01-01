"""Границы сигнала, исполнения и денег."""

import unittest
from unittest.mock import patch
import sys
from pathlib import Path
from fractions import Fraction as Q

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint


class TestReport(unittest.TestCase):
    def test_signal_without_outcomes(self):
        with patch.object(joint.feed, "tasks", side_effect=AssertionError):
            text = joint.lookup(signal="MSFT-36000-BUY")
            self.assertIn("30,90 USD", text)
            self.assertIn("30,89 USD", text)
            self.assertNotIn("Исходы R23", text)

    def test_reserve_and_partial(self):
        key = "MSFT-36000-BUY"
        p = joint.protect()[key][1]
        t = joint.group_tasks()[key][-1]
        r, offsets = joint.combine(t, p)
        self.assertEqual((r["guarded"], r["fixed"]), ("FAIL", "PASS"))
        self.assertEqual(offsets[0]["lo"], 8145)
        self.assertEqual(
            Q(offsets[10]["reserve"]) - Q(offsets[0]["reserve"]), Q("300.09")
        )
        self.assertEqual(Q(offsets[10]["rows"][0]["paid_usd"]), Q("309105.603870"))

    def test_incomplete_sale(self):
        key = "AMZN-39600-SELL"
        p = joint.protect()[key][1]
        t = joint.group_tasks()[key][2]
        r, offsets = joint.combine(t, p)
        self.assertEqual(r["fixed"], "UNKNOWN")
        sale = offsets[10]["rows"][0]
        self.assertEqual(
            (sale["scope"], sale["q_lo"], sale["q_hi"]), ("VISIBLE_ONLY", 1607, 2000)
        )
        self.assertEqual(Q(sale["available_usd"]), 0)
        self.assertGreater(Q(sale["pending_usd"]), 0)


if __name__ == "__main__":
    unittest.main()
