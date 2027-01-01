"""Общие даты и существенные денежные границы."""

from pathlib import Path
import sys
import unittest
from decimal import Decimal as D

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r188 import feed


class TestPaths(unittest.TestCase):
    def test_strict_end(self):
        for key, rows in feed.paths("R133").items():
            self.assertEqual(len(rows), 27)
            self.assertEqual(
                [(r["date"], r["phase"]) for r in rows[23:25]],
                [("2019-06-28", "STRICT"), ("2019-12-31", "FLAT")],
            )
            self.assertEqual(rows[23]["months"], 270)
            self.assertEqual(rows[-1]["months"], 300)
            self.assertEqual(
                rows[23]["nav_usd"],
                next(
                    a["nav_usd"]
                    for a in feed.horizons()
                    if a["book"] == key and a["scope"] == "STRICT"
                ),
            )

    def test_controls(self):
        b = feed.paths("M03")
        for r in feed.controls():
            _, m = r["pair"].split("-")
            self.assertEqual(
                b["H"][-1]["nav_usd"] - b[m][-1]["nav_usd"], r["nav_diff_usd"]
            )
            self.assertIsNone(b[m][0]["point"])
            self.assertEqual(b[m][1]["point"], 0)
            self.assertEqual(b[m][-1]["point"], 24)

    def test_account(self):
        b = feed.paths("R67")
        for path in b.values():
            self.assertEqual(
                [r["date"] for r in path if r["phase"] == "PLAN_CLOSE_3"][0],
                "2020-06-12",
            )
            self.assertEqual(path[0]["equity_usd"], 0)
            self.assertEqual(path[1]["price_change_usd"], 0)
            self.assertEqual(
                sum(r["earned_usd"] - r["paid_net_usd"] for r in path[1:]),
                path[-1]["rights_usd"],
            )
        self.assertEqual(
            b["B"][-1]["nav_usd"] - b["H"][-1]["nav_usd"], D("3833.103344")
        )


if __name__ == "__main__":
    unittest.main()
