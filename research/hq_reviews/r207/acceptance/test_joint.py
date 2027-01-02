import sys, unittest
from fractions import Fraction as F
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from r207 import feed
from r207.acceptance import app, joint

KEY = "AMZN-36000-BUY/"


class Checks(unittest.TestCase):
    def test_timing(self):
        with patch.object(feed, "marks", side_effect=AssertionError):
            with patch.object(feed, "arrivals", side_effect=AssertionError):
                self.assertEqual(
                    app.resolve(KEY + "USD10000", "signal")["order"]["shares"], 44
                )
            x = app.resolve(KEY + "USD100000", "arrival")
            self.assertEqual((x["order"]["lo"], x["order"]["hi"]), (100, 372))
            self.assertEqual(x["cash"]["cash_cut"], 0)
            self.assertEqual(x["capacity"]["dollar"]["sure"]["max_usd"], 22650)

    def test_fee(self):
        t = app.resolve(KEY + "USD250000", "arrival")["cash"]
        self.assertEqual(t["reserve_breach"], "FEE")
        self.assertLessEqual(t["target_gross"], t["cash_limit"])
        self.assertLess(t["cash_limit"], t["reserve"])
        self.assertGreater(t["cash_cut"], 0)

    def test_missing(self):
        self.assertEqual(
            app.resolve("AMZN-55800-SELL/USD10000", "report")["loss"]["safe_status"],
            "NO_NEXT",
        )

    def test_touch(self):
        self.assertEqual(
            joint.compare(
                dict(AMZN=(F(1, 4), F(1, 2)), MSFT=(0, F(1, 4)), INTC=(0, 0))
            ),
            "UNKNOWN",
        )


if __name__ == "__main__":
    unittest.main()
