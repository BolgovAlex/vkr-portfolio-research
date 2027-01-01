import sys
import unittest
from datetime import date, timedelta
from decimal import Decimal as D
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r189 import feed
from r189.results.sol_1.api import pair


def path(book, navs):
    first_trade = date(2020, 1, 2)
    rows = []
    for index, value in enumerate([150, *navs]):
        nav = D(value)
        day = first_trade + timedelta(days=30 * (index - 1) if index else -1)
        if index in (0, len(navs)):
            equity = nav if index else D(0)
        else:
            equity = nav / (2 if book == "H" else 4)
        rows.append({
            "book": book, "date": day.isoformat(), "point": index - 1 if index else None,
            "phase": "M03_R2" if index else "START",
            "nav_usd": nav, "cash_usd": nav - equity, "pending_usd": D(0),
            "rights_usd": D(0), "equity_usd": equity,
            "gross_usd": D(0) if index else None, "fee_usd": D(0) if index else None,
        })
    return rows


class PairTest(unittest.TestCase):
    def setUp(self):
        self.h = path("H", [100, 120, 120, 84, 84] + [110] * 8)
        self.m = path("M3", [100, 100, 96] + [105] * 10)
        self.windows = [{
            "window": 0, "lo": 1, "hi": 13, "start": self.h[1]["date"],
            "end": self.h[-1]["date"], "days": 360, "steps": 12,
        }]

    def test_loss_drawdown_and_exposure_on_the_same_window(self):
        result = pair(self.h, self.m, self.windows)
        w = result["windows"][0]
        self.assertEqual((D(w["loss_diff_pp"]), D(w["drawdown_diff_pp"])), (-5, 26))
        self.assertEqual(w["ordering"], "OPPOSITE")
        self.assertEqual(result["h_lower_loss_higher_drawdown"], 1)
        h = result["largest_drawdown_gap"]["left"]
        self.assertEqual((D(h["start_equity_pct"]), D(h["mean_equity_pct"])), (50, 50))
        self.assertEqual(h["observations"], 12)
        self.assertEqual((h["peak"], h["trough"]), (self.h[2]["date"], self.h[4]["date"]))

    def test_ties_use_exact_ratios_before_formatting(self):
        self.h[-1].update(nav_usd=D(105), equity_usd=D(105))
        w = pair(self.h, self.m, self.windows)["windows"][0]
        self.assertEqual(w["ordering"], "TIE")
        self.assertEqual(D(w["drawdown_diff_pp"]), 26)
        nav = D("105.000000000000001")
        self.h[-1].update(nav_usd=nav, equity_usd=nav)
        w = pair(self.h, self.m, self.windows)["windows"][0]
        self.assertEqual(D(w["loss_diff_pp"]), 0)
        self.assertEqual(w["ordering"], "OPPOSITE")
        h = path("H", [100, 96] + [110] * 11)
        w = pair(h, self.m, self.windows)["windows"][0]
        self.assertEqual((D(w["loss_diff_pp"]), D(w["drawdown_diff_pp"])), (-5, 0))
        self.assertEqual(w["ordering"], "TIE")

    def test_window_does_not_start_before_its_operations(self):
        self.windows[0]["lo"] = 0
        with self.assertRaisesRegex(ValueError, "^STOP bounds$"):
            pair(self.h, self.m, self.windows)

    def test_money_identity_is_checked_below_a_cent(self):
        self.h[3]["cash_usd"] -= D("0.00000001")
        with self.assertRaisesRegex(ValueError, "^STOP balances$"):
            pair(self.h, self.m, self.windows)

    def test_archived_h_m3(self):
        rows = feed.paths()
        result = pair(rows["H"], rows["M3"], feed.windows())
        self.assertEqual((result["opposite_count"], result["same_count"], result["tie_count"]),
                         (10, 3, 0))
        self.assertEqual([w["ordering"] for w in result["boundary_windows"]],
                         ["OPPOSITE", "OPPOSITE"])
        w = result["largest_drawdown_gap"]
        self.assertEqual(w["window"], 8)
        self.assertEqual(round(D(w["drawdown_diff_pp"]), 8), D("14.50976534"))


if __name__ == "__main__":
    unittest.main()
