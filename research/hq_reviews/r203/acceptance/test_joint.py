"""Точечные пробы сигнала, денег и неполного ценового ориентира"""

import sys, unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from r203.acceptance import app


class Joint(unittest.TestCase):
    def test_isolated_signal(self):
        with (
            patch.object(app.feed, "replies", side_effect=AssertionError),
            patch.object(app.feed, "endings", side_effect=AssertionError),
        ):
            before = app.inspect("B/2020-04-30", False, "CUSIP.023135106")
        self.assertNotIn("final", before)
        self.assertNotIn("q", before["position"])
        self.assertEqual(before["shortfall"], 35472037471)

    def test_cash_and_loss(self):
        r = app.inspect("B/2020-04-30", True, "CUSIP.023135106")
        self.assertEqual(r["position"]["rejected"], 126520000)
        self.assertEqual(r["change"], 852649472)
        self.assertEqual(r["total"], 1316550528)
        self.assertEqual(r["settled_on"], "2020-05-06")
        self.assertEqual(r["early_cover"], "PASS")

    def test_missing(self):
        r = app.inspect("B/2020-02-28", True)
        self.assertEqual(r["reversal"], "UNKNOWN")
        self.assertIsNone(r["total"])
        self.assertEqual(len(r["formula"]["total"]["coeff"]), 4)
        self.assertIsNotNone(r["execution"])

    def test_known_cost(self):
        plan = app.inspect("B/2020-01-31")
        self.assertIsNone(plan["target_reserve"])
        self.assertIn("от 54 074,507487", app.describe(plan))
        first = app.inspect("B/2019-12-31")
        self.assertEqual(first["target_reserve"], first["reserve"])
        report = app.inspect("B/2020-11-30", True, "CUSIP.025537101")
        self.assertIsNone(report["position"]["cut"])
        self.assertIn("Цена 85,210000   Комиссия 2,760804", app.describe(report))

    def test_sign(self):
        r = app.inspect("H/2020-01-31", True)
        self.assertEqual(
            (r["execution"], r["total"], r["reversal"]), (150525349, -1636604651, "YES")
        )


if __name__ == "__main__":
    unittest.main()
