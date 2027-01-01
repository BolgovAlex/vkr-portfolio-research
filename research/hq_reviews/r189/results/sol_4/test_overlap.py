"""Авторские проверки общего календаря и весов перекрытия"""

from datetime import date, timedelta
from decimal import Decimal as D, localcontext
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r189.results.sol_4.api import overlap, study


def panel(shock_step):
    first = date(2017, 4, 3)
    dates = [first + timedelta(days=30 * i) for i in range(25)]
    rows = [
        dict(book="H", date="2017-03-31", phase="START", point=None, nav_usd=D(1000),
             cash_usd=D(1000), pending_usd=D(0), rights_usd=D(0), equity_usd=D(0))
    ]
    for step, day in enumerate(dates):
        nav = D(80) if shock_step is not None and step >= shock_step else D(100)
        rows.append(dict(
            book="H", date=day.isoformat(), phase="M03_R2", point=step, nav_usd=nav,
            cash_usd=nav, pending_usd=D(0), rights_usd=D(0), equity_usd=D(0),
        ))
    windows = [
        dict(window=i, lo=i + 1, hi=i + 13, start=dates[i].isoformat(),
             end=dates[i + 12].isoformat(), days=360, steps=12)
        for i in range(13)
    ]
    return rows, windows


class OverlapTests(unittest.TestCase):
    def test_shared_boundary_is_one_date_and_no_shared_intervals(self):
        rows, windows = panel(12)
        with localcontext() as ctx:
            ctx.prec = 4
            result = overlap(rows, list(reversed(windows)))
        self.assertEqual(result["counts"], [*range(1, 13), *range(12, 0, -1)])
        self.assertEqual(sum(result["counts"]), 156)
        self.assertEqual(result["joint_steps"][0][0], 12)
        self.assertEqual(result["joint_steps"][0][1], 11)
        self.assertEqual(result["joint_steps"][0][12], 0)
        self.assertEqual((result["worst_step"], result["worst_count"]), (12, 12))
        self.assertEqual(result["boundary"]["start_nav_usd"], "100.00000000")
        self.assertEqual(result["boundary"]["first_factor"], "0.80000000")
        self.assertEqual(result["boundary"]["second_factor"], "1.00000000")
        self.assertEqual(result["boundary_growth_pct"], "-20.00000000")
        with localcontext() as ctx:
            ctx.prec = 60
            expected = (D(12) / 13 - D("0.5")) * D("0.8").ln() * 100
            self.assertLess(abs(D(result["repeat_effect_log_pp"]) - expected), D("1e-55"))

    def test_edge_loss_has_the_opposite_weight_and_flat_ties_use_first_step(self):
        edge = overlap(*panel(1))
        self.assertEqual((edge["worst_step"], edge["worst_count"]), (1, 1))
        self.assertGreater(D(edge["repeat_effect_log_pp"]), 0)
        flat = overlap(*panel(None))
        self.assertEqual(flat["worst_step"], 1)
        self.assertEqual(flat["largest_abs_contribution"]["step"], 1)
        self.assertEqual(D(flat["repeat_effect_log_pp"]), 0)

    def test_inconsistent_calendar_stops(self):
        rows, windows = panel(12)
        windows[0]["lo"] = 0
        with self.assertRaisesRegex(ValueError, "^STOP$"):
            overlap(rows, windows)

    def test_inconsistent_nav_stops(self):
        rows, windows = panel(12)
        rows[1]["rights_usd"] = D("0.01")
        with self.assertRaisesRegex(ValueError, "^STOP$"):
            overlap(rows, windows)

    def test_saved_panel(self):
        result = study()
        common = result["calendar"]
        self.assertEqual((common["interval_occurrences"], common["repeat_occurrences"]), (156, 132))
        self.assertEqual((common["pairs_sharing_steps"], common["total_pairs"]), (77, 78))
        with localcontext() as ctx:
            ctx.prec = 60
            for book, data in result["books"].items():
                with self.subTest(book=book):
                    delta = D(data["repeat_effect_log_pp"])
                    total = sum(D(row["repeat_contribution_log_pp"]) for row in data["monthly"])
                    self.assertLess(abs(delta - total), D("1e-55"))
                    b = data["boundary"]
                    self.assertLess(abs(D(b["first_factor"]) * D(b["second_factor"]) - D(b["full_factor"])),
                                    D("1e-55"))
                    self.assertLess(delta, 0)
        m10 = result["books"]["M10"]
        self.assertEqual(D(m10["repeat_effect_log_pp"]).quantize(D("0.000001")), D("-1.977044"))
        self.assertEqual((m10["worst_step"], m10["worst_count"]), (3, 3))
        self.assertEqual(m10["largest_abs_contribution"]["step"], 2)


if __name__ == "__main__":
    unittest.main()
