"""Авторские проверки на вымышленных суммах"""

from math import log
import unittest

from api import FEE, liquidity
from run import disclose, feasible, summarize


def package(current, exit_value, target):
    buys = sum(max(new - old, 0) for old, new in zip(current, target, strict=True))
    sells = exit_value + sum(max(old - new, 0) for old, new in zip(current, target, strict=True))
    return dict(x=target, A=1 - FEE * (buys + sells), buys=buys, sells=sells)


class LiquidityTests(unittest.TestCase):
    def test_zero_receipts_allows_funded_and_rejects_shortfall(self):
        c = (0.50, 0.0)
        points = {"H": dict(x=(0.50, 0.04)), "B": dict(x=(0.50, 0.10))}
        row = dict(c=c, e=0.45, points=points)
        enough = liquidity(row, "H", False)
        blocked = liquidity(row, "B", False)
        self.assertEqual((enough["proceeds"], enough["fraction"]), (0.0, 0.0))
        self.assertEqual((blocked["proceeds"], blocked["fraction"]), (0.0, None))
        self.assertTrue(feasible(liquidity(row, "B", True), 1.0))

    def test_100_percent_boundary_and_fee_on_both_sides(self):
        exit_value = 0.25
        net_sale = exit_value * (1 - FEE)
        buys = net_sale / (1 + FEE)
        row = dict(c=(0.75, 0.0), e=exit_value, points={"M": dict(x=(0.75, buys))})
        cash = liquidity(row, "M", True)
        self.assertEqual(cash, dict(initial=0.0, required=net_sale, proceeds=net_sale, fraction=1.0))
        self.assertTrue(feasible(cash, 1.0))
        self.assertFalse(feasible(cash, 0.5))
        self.assertIsNone(liquidity(row, "M", False)["fraction"])

        row["points"]["M"]["x"] = (0.75, buys / 2)
        half = liquidity(row, "M", True)
        self.assertEqual(half["fraction"], 0.5)
        self.assertTrue(feasible(half, 0.5))

    def test_nonzero_ineligible_exit_and_balance_on_preserved_choices(self):
        c, e = (0.60, 0.0), 0.30
        points = {"H": package(c, e, (0.60, 0.05)), "B": package(c, e, (0.60, 0.14))}
        rows = [dict(day=i, ready=True, c=c, e=e, points=points, choice=dict(mix="B", H="H"),
                     g=dict(H=1.0, B=1.01), d=log(1.01)) for i in range(10)]
        cash_month = package((), 0.20, ())
        rows.append(dict(day=10, ready=False, c=(), e=0.20,
                         points={"H": cash_month, "B": cash_month}, choice=dict(mix="H", H="H")))
        result = summarize(rows, counts=(11, 10))
        groups = {(r["available_pct"], r["allow_exit"], r["group"]): r for r in result["groups"]}
        before = groups[0, True, "only_H"]
        after = groups[50, True, "both"]
        self.assertEqual((before["months"], before["switches"]), (10, 10))
        self.assertEqual((after["months"], after["switches"]), (11, 10))
        self.assertAlmostEqual(after["mean_log_bp"], log(1.01) * 10_000 * 10 / 11)
        self.assertEqual((before["mean_log_bp"], before["effect_status"]), (after["mean_log_bp"], "OK"))
        self.assertEqual(groups[0, True, "both"]["effect_status"], "STRUCTURAL_ZERO")
        self.assertEqual(result["delayed_exit"]["both_lost"], 10)
        self.assertEqual(result["delayed_exit"]["switches_lost"], 10)

    def test_public_differences_require_five_distinct_nonzero_months(self):
        changes = {i: 0.001 for i in range(12)}
        changes[12] = 1e-12
        full = set(changes)
        queries = [
            ("total", full), ("small_residual", set(range(11))),
            ("safe_half", set(range(6))), ("overlap", set(range(1, 7))),
            ("dust", {12}), ("zero", set()),
        ]
        data = disclose(changes, full, queries, 13)
        self.assertEqual(data["total"][1], "OK")
        self.assertEqual(data["safe_half"][1], "OK")
        for key in ("small_residual", "overlap", "dust"):
            self.assertEqual(data[key], (None, "SUPPRESSED"))
        self.assertEqual(data["zero"], (0.0, "STRUCTURAL_ZERO"))


if __name__ == "__main__":
    unittest.main()
