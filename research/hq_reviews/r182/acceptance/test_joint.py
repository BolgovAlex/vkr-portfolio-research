from pathlib import Path
from decimal import Decimal as D
import unittest
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from app import feed, report


class Money(unittest.TestCase):
    def test_requirements(self):
        for b in feed.cases():
            r = report(b, "100000.00")
            goal = r["goals"]["99"]
            self.assertEqual(goal["price_only_status"], "IMPOSSIBLE")
            self.assertLess(D(goal["bounds"]["price_only_ceiling_pct"]["high"]), 99)
            self.assertGreater(D(goal["bounds"]["need_u_pp"]["low"]), 0)
            self.assertEqual(r["goals"]["95"]["price_only_status"], "POSSIBLE")
            for x in r["scopes"].values():
                self.assertEqual(x["cash_per_100k_nav"]["change"]["direction"], "UP")
                self.assertEqual(x["priority"]["rank_reverses"], b.key != "E")

    def test_notional_vs_capital(self):
        b = feed.book("B")
        v = report(b, "100000")
        self.assertEqual(v["scaled"]["parts_usd"]["P"], "15399.07")
        self.assertEqual(v["scaled"]["parts_usd"]["Z"], "1.70")
        s = v["scopes"]["STRICT"]
        self.assertLess(D(s["phase"]["difference_vs_other_pp"][1]), 0)
        self.assertEqual(
            round(D(s["cash_per_100k_nav"]["missing_usd"]), 2), D("13686.68")
        )
        other = report(b, "0.01")
        self.assertEqual(other["goals"], v["goals"])
        self.assertEqual(other["scopes"], v["scopes"])
        self.assertEqual(other["scaled"]["parts_usd"]["Z"], "0.00")
        self.assertGreater(D(other["pct_assigned"]["Z"]), 0)
        with self.assertRaises(ValueError):
            report(b, "-100")

    def test_phase_not_identified(self):
        r = report(feed.book("E"), "100000.00")
        lo, hi = map(D, r["scopes"]["STRICT"]["phase"]["difference_vs_other_pp"])
        self.assertTrue(lo < 0 < hi)
        self.assertEqual(r["scopes"]["ALL"]["priority"]["zero"], 0)


if __name__ == "__main__":
    unittest.main()
