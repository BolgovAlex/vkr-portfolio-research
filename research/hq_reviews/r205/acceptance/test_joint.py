"""Общий порог и временная граница программы R205"""

from pathlib import Path
import sys, unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from r205 import feed
from r205.acceptance import app, joint


class Budget(unittest.TestCase):
    def test_threshold(self):
        for m, b in zip(feed.BOOKS, (261, 282, 261)):
            group = [c for c in feed.cases() if c["book"] == m]
            self.assertEqual(joint.threshold(group), b)
            for x in (b - 1, b):
                a = [joint.coverage(c, x) for c in group]
                self.assertEqual(
                    20 * sum(t["compatible"] for t in a)
                    >= 19 * sum(t["weight"] for t in a),
                    x == b,
                )

    def test_before(self):
        with patch.object(feed, "replies", side_effect=AssertionError):
            z = app.budget("B/2020-06-30", None)
            self.assertEqual(
                (z["stage"], z["budget_bp"], z["risk"]["worst"]),
                ("SIGNAL", 29, 267217289),
            )
            self.assertNotIn("execution", z)
            self.assertNotIn("q", next(iter(z["orders"].values())))
            x = app.budget(z["id"], 30)
            self.assertLessEqual(z["risk"]["worst"] * 400, z["start"])
            self.assertGreater(x["risk"]["worst"] * 400, z["start"])

    def test_compatibility(self):
        a = app.budget("B/2020-04-30", 100, True)["orders"]["CUSIP.278642103"]
        self.assertEqual(
            (a["bound"], a["price"], a["cost"], a["status"]),
            (3945, 3925, 176940725, "OUTSIDE"),
        )
        b = app.budget("B/2020-02-28", 100, True)["orders"]["CUSIP.00206R102"]
        self.assertEqual(
            (b["price"], b["q"], b["rate_bp"], b["status"]), (None, 0, None, "REJECTED")
        )

    def test_missing(self):
        rs = feed.replies()
        key = "B/2020-02-28"
        del rs[key]["fills"]["CUSIP.00206R102"]
        with (
            patch.object(feed, "replies", return_value=rs),
            self.assertRaises((ValueError, KeyError)),
        ):
            app.budget(key, 100, True)


if __name__ == "__main__":
    unittest.main()
