import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from dataclasses import replace
from fractions import Fraction as Q

sys.path.insert(0, str(Path(__file__).resolve().parent))
import app
from joint import transition


class Tests(unittest.TestCase):
    def test_decision_only(self):
        with patch.object(app.feed, "_load", side_effect=AssertionError):
            r = app.signal("B", "2020-04-30")
        self.assertEqual(set(r), {"book", "signal", "opening", "plan"})
        self.assertEqual(r["plan"]["slack_usd"], "226.748953")
        self.assertTrue(
            all(
                {"fill", "price_usd", "execution", "fee_usd"}.isdisjoint(x)
                for x in r["plan"]["rows"]
            )
        )

    def test_refused_sale(self):
        p = app.feed.period("B", "2020-04-30")
        r = app.report(p)
        key = "CUSIP.023135106"
        self.assertEqual(r["positions_after_fills"][key], 4)
        nxt = app.feed.period("B", r["end"])
        transition(r, nxt)
        del r["positions_after_fills"][key]
        with self.assertRaises(ValueError):
            transition(r, nxt)

    def test_repeated_fee(self):
        p = app.feed.period("B", "2020-04-30")
        bad = replace(p.days[0], commission=2 * p.days[0].commission)
        with self.assertRaises(ValueError):
            app.report(replace(p, days=(bad, *p.days[1:])))

    def test_cash(self):
        row = app.close("B", "2020-12-03")
        self.assertEqual(Q(row["cash_usd"]), Q("1613.137807"))
        self.assertEqual(
            Q(row["pending_usd"]) + Q(row["rights_usd"]), Q("66857.596007")
        )
        with self.assertRaises(ValueError):
            app.close("B", "2020-12-05")


if __name__ == "__main__":
    unittest.main()
