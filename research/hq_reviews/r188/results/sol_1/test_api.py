import sys
import unittest
from decimal import Decimal as D, localcontext
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r188 import feed
from r188.results.sol_1.api import compare


def path(book, navs):
    rows = []
    for index, value in enumerate(navs):
        nav = D(value)
        equity = nav if index == 1 else D(50) if index == 2 else D(0)
        rows.append({
            "book": book, "date": f"2021-01-{index + 1:02d}",
            "phase": "START" if index == 0 else "M03_R2",
            "point": index - 1 if 1 <= index <= 5 else None,
            "nav_usd": nav, "cash_usd": nav - equity, "pending_usd": D(0),
            "rights_usd": D(0), "equity_usd": equity,
            "gross_usd": D(0), "fee_usd": D(0),
        })
    return rows


def bp(numerator, denominator):
    with localcontext() as ctx:
        ctx.prec = 50
        return (D(numerator) / D(denominator)).ln() * 10_000


class CompareTest(unittest.TestCase):
    def setUp(self):
        self.h = path("H", [1000, 990, 1000, 1010, 980, 980, 981])
        self.m = path("M3", [1000] * len(self.h))
        self.control = {
            "pair": "H-M3", "intervals": 4,
            "monthly_log_bp": round(bp(980, 990) / 4, 8),
            "delta_bp": D("4.15628459"), "lower_bp": D(-90), "upper_bp": D(90),
            "verdict": "UNDECIDED", "drawdown_diff_pp": D(5),
            "turnover_diff_pp": D(25), "limits_met": "True", "adaptive_var": "UNKNOWN",
        }

    def test_growth_and_count_give_different_leaders(self):
        result = compare(self.h, self.m, self.control)
        self.assertAlmostEqual(D(result["total_log_bp"]), bp(981, 1000), places=11)
        self.assertAlmostEqual(D(result["initial_log_bp"]), bp(990, 1000), places=11)
        self.assertAlmostEqual(D(result["monthly_log_bp"]), bp(980, 990) / 4, places=11)
        self.assertAlmostEqual(D(result["after_s01_log_bp"]), bp(981, 980), places=11)
        self.assertEqual((result["positive"], result["zero"], result["negative"]), (2, 1, 1))
        self.assertEqual(result["leaders"], {"by_count": "H", "by_s01_growth": "M3", "by_total_growth": "M3"})
        worst = result["extremes"]["largest_negative"]
        self.assertEqual((worst["start"], worst["end"]), ("2021-01-04", "2021-01-05"))
        self.assertAlmostEqual(D(worst["log_bp"]), bp(980, 1010), places=11)
        self.assertEqual(result["calendar"]["s01_start"], "2021-01-02")
        exposure = result["exposure"]["left"]
        self.assertEqual((exposure["zero_equity"], exposure["partial_equity"],
                          exposure["full_equity"], exposure["longest_zero_equity"]), (5, 1, 1, 4))
        self.assertEqual(D(result["end_allocation"]["difference_usd"]["cash_usd"]), -19)

    def test_limits_are_inclusive_without_inferring_adaptive_var(self):
        result = compare(self.h, self.m, self.control)
        self.assertIs(result["limits_met"], True)
        self.assertEqual(result["adaptive_var"], "UNKNOWN")
        self.control.update(turnover_diff_pp=D("25.00000001"), limits_met="False")
        result = compare(self.h, self.m, self.control)
        self.assertIs(result["limits_met"], False)
        self.assertEqual(result["s01"]["comparative_limits"], {"drawdown": True, "turnover": False})

    def test_missing_point_and_calendar_disagreement_have_distinct_statuses(self):
        self.h[1]["point"] = self.m[1]["point"] = None
        with self.assertRaisesRegex(ValueError, "^UNKNOWN points$"):
            compare(self.h, self.m, self.control)
        self.m[2]["date"] = "2021-01-03T00:00:00"
        with self.assertRaisesRegex(ValueError, "^STOP calendar$"):
            compare(self.h, self.m, self.control)

    def test_money_identity_is_checked_below_a_cent(self):
        self.h[-1]["cash_usd"] -= D("0.00000001")
        with self.assertRaisesRegex(ValueError, "^STOP balances$"):
            compare(self.h, self.m, self.control)


    def test_published_h_m3_paths(self):
        rows = feed.paths("M03")
        control = next(row for row in feed.controls() if row["pair"] == "H-M3")
        result = compare(rows["H"], rows["M3"], control)
        self.assertEqual(round(D(result["total_log_bp"]), 8), D("391.59638218"))
        self.assertEqual(round(D(result["monthly_log_bp"]), 8), control["monthly_log_bp"])
        self.assertEqual((result["positive"], result["zero"], result["negative"]), (10, 0, 14))
        self.assertEqual((result["verdict"], result["limits_met"], result["adaptive_var"]),
                         ("UNDECIDED", False, "UNKNOWN"))


if __name__ == "__main__":
    unittest.main()
