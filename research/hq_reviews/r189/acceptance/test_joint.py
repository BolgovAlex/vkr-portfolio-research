from decimal import Decimal as D
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint


class TestRisk(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.summary, cls.events, cls.pairs = joint.assemble()

    def test_denominators(self):
        rows = [r for r in self.events if r["gain_with_drop"]]
        self.assertEqual(
            (len(self.events), sum(r["gain"] for r in self.events), len(rows)),
            (52, 48, 8),
        )
        self.assertEqual({r["window"] for r in rows}, {7, 10, 11, 12})
        self.assertEqual(
            {(r["peak"], r["peak_last"], r["peak_dates"]) for r in rows},
            {("2018-09-04", "2018-09-28", 19)},
        )
        self.assertEqual({r["trough"] for r in rows}, {"2018-10-29", "2018-11-23"})
        self.assertTrue(all(r["recovery"] is None for r in rows))
        self.assertEqual(sum(r["boundary_gain_with_drop"] for r in self.summary), 2)
        self.assertEqual(sum(r["opposite"] for r in self.events), 10)
        self.assertEqual(sum(r["ordering"] == "OPPOSITE" for r in self.pairs), 21)

    def test_tail_and_split(self):
        self.assertTrue(
            all(
                r["worst_window"] == 9 and D(r["boundary_var95_pct"]) < 0
                for r in self.summary
            )
        )
        h = self.summary[0]
        self.assertEqual(round(D(h["var95_pct"]), 6), D("4.844167"))
        self.assertEqual(round(D(h["omitting_worst_var95_pct"]), 6), D("0.160342"))
        for r in self.summary:
            self.assertEqual(r["adaptive_var"], "UNKNOWN")

    def test_close_at_right_boundary(self):
        rows = joint.feed.paths()["M1"]
        w = joint.feed.windows()[10]
        value = joint.interval(rows, w, D("-1.422856178397"))
        rows[w["hi"] + 1]["nav_usd"] = D("9999999")
        self.assertEqual(value, joint.interval(rows, w, value["loss_pct"]))
        with self.assertRaisesRegex(ValueError, "STOP"):
            joint.interval(rows, dict(w, lo=w["lo"] - 1), value["loss_pct"])


if __name__ == "__main__":
    unittest.main()
