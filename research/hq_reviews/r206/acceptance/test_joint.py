"""Риск полного количества, граница времени и совместимость"""

import sys, unittest
from unittest.mock import patch
from pathlib import Path
from fractions import Fraction as F

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from r206 import feed
from r206.acceptance import app, joint


class Limits(unittest.TestCase):
    def test_prefix(self):
        with patch.object(feed, "replies", side_effect=AssertionError):
            z = app.allocate("H/2020-11-30")
        self.assertNotIn("with_known_prices", z)
        o = z["orders"]["CUSIP.375558103"]
        self.assertNotIn("price", o)
        self.assertEqual((o["common"], o["bound"]), (6134, 6082))
        r = app.allocate(z["id"], True)
        y = r["orders"]["CUSIP.375558103"]
        self.assertEqual(
            (y["q"], y["price"], y["common_compatible"], y["compatible"]),
            (191, 6112, True, False),
        )
        self.assertEqual(r["with_known_prices"]["compatible"], 25303940000)

    def test_filtered_counts(self):
        import io, json
        from contextlib import redirect_stdout

        args = ["H", "2020-11-30", "--report", "--issue", "CUSIP.375558103"]
        tmp = io.StringIO()
        with redirect_stdout(tmp):
            self.assertEqual(app.main(args + ["--json"]), 0)
        row = json.loads(tmp.getvalue())
        self.assertEqual(len(row["orders"]), 1)
        self.assertEqual(
            row["counts"], dict(equal_count=8, common_count=9, maximum_count=9)
        )
        self.assertEqual(row["compatible"], 13715970000)
        self.assertIn("равные суммы - 8 на 13 715,97 USD", app.text(row, args[-1]))

    def test_full_risk(self):
        o = dict(sent=10, q=5, m=10000, limit=10500, price=10096, fee=151440)
        self.assertEqual(feed.item(o), dict(u=9902880, v=500000000))
        self.assertFalse(feed.compatible(o, feed.cap(o, 9902879)))

    def test_inverse(self):
        cs = [c for c in feed.cases() if c["book"] == "M"]
        t = joint.inverse(cs)
        self.assertEqual(F(t["min_bp"]), F(797887136000, 19261796921))
        self.assertLess(F(t["share_before"]), F(19, 20))
        self.assertGreaterEqual(F(t["share"]), F(19, 20))
        self.assertEqual(t["at_25"]["compatible"], 539303400000)

    def test_rejection(self):
        k = "B/2020-02-28"
        q = "CUSIP.00206R102"
        reply = feed.replies()[k]
        self.assertIsNone(app.allocate(k, True)["orders"][q]["compatible"])
        del reply["fills"][q]
        with (
            patch.object(feed, "replies", return_value={k: reply}),
            self.assertRaises(ValueError),
        ):
            app.allocate(k, True)


if __name__ == "__main__":
    unittest.main()
