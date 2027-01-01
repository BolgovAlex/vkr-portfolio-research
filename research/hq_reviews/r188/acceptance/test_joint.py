import sys
import unittest
from decimal import Decimal as D
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint


class TestJoint(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.summary, cls.parts, cls.controls, cls.charts = joint.assemble()

    def test_difference(self):
        full, first, last = [x for x in self.parts if x["pair"] == "B-H"]
        self.assertEqual((first["end"], last["start"]), ("2020-06-11",) * 2)
        self.assertEqual(
            [D(x["change_usd"]) for x in (full, first, last)],
            list(map(D, ("3833.103344", "3541.761767", "291.341577"))),
        )
        for row in (full, first, last):
            self.assertTrue(row["dominant"] and row["alternate_dominant"])
            self.assertEqual(D(row["unresolved_usd"]), 0)
        self.assertGreater(D(first["weight_usd"]), 0)
        self.assertLess(D(last["weight_usd"]), 0)

    def test_points(self):
        dates = self.charts["R133"]["dates"]
        self.assertEqual(
            (len(dates), dates[23], dates[-1]), (27, "2019-06-28", "2021-12-31")
        )
        diffs = [
            D(r["drawdown_pct"]) - D(r["checkpoint_drawdown_pct"])
            for r in self.summary
            if r["scope"] == "STRICT"
        ]
        self.assertEqual(
            [round(x, 2) for x in (min(diffs), max(diffs))], [D("7.17"), D("10.78")]
        )

    def test_calendar(self):
        self.assertEqual(len(self.charts["M03"]["dates"]), 503)
        self.assertNotIn("B", self.charts["M03"]["series"])
        self.assertEqual(
            [c["pair"] for c in self.controls if c["verdict"] == "EQUIVALENT"], ["H-M1"]
        )
        for c in self.controls:
            self.assertEqual(int(c["intervals"]), 24)
            self.assertEqual(c["adaptive_var"], "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
