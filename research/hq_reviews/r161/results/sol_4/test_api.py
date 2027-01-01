from math import fsum
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r154.feed import SLIPS
from r161 import feed
from r161.results.sol_4.api import _breaches, _checks, friction


def snapshot(day, bp, cash, sales, buys, positions, status="YES", choice=True):
    slip = bp / 10_000
    fee = 0.001
    a, b = slip + fee * (1 + slip), slip + fee * (1 - slip)
    amounts = tuple(buys * x / fsum(positions) for x in positions)
    return dict(
        day=day, end=day + 1, cash=cash, sales=sales, a=a, b=b,
        A=1 - a * buys - b * sales, p={"C": amounts}, x={"C": positions},
        slip_bp=bp, rho_pct=0, status=status, choice=choice,
    )


class FrictionTests(unittest.TestCase):
    def test_cash_boundary_and_sale_receivable(self):
        row = snapshot(1, 0, 0.2003, 0.30, 0.20, (0.06997,) * 10)
        checks = _checks(row)
        reserve, slope = checks[0]
        self.assertAlmostEqual(10_000 * reserve / slope, 4.995004995, places=9)
        self.assertEqual(_breaches(checks, 4), (False, False, False))
        self.assertEqual(_breaches(checks, 5), (True, False, False))
        self.assertAlmostEqual(checks[1][1] / 0.8, 0.4999, places=14)
        self.assertAlmostEqual(checks[2][1] / 0.1, 0.4999, places=14)

    def test_tolerance_is_in_opening_capital_units(self):
        buys, sales = 0.2, 0.3
        debit = (1 + 0.001) * (1 + 0.01) * buys
        for slack, failed in ((0.0, False), (-feed.EPS / 2, False), (-feed.EPS * 2, True)):
            row = snapshot(1, 0, debit + slack, sales, buys, (0.06997,) * 10)
            with self.subTest(slack=slack):
                self.assertEqual(_breaches(_checks(row), 100), (failed, False, False))

    def test_counts_union_and_forecast_unknown_separately(self):
        cash_bound = snapshot(1, 0, 0.2003, 0.30, 0.20, (0.06997,) * 10)
        at_caps = snapshot(2, 0, 0.30024, 0.10, 0.20, (0.09997,) * 8)
        idle = snapshot(3, 0, 0.70, 0.30, 0, (), "UNKNOWN", False)
        panels = {0: (cash_bound, at_caps, idle)}
        for bp in SLIPS[1:]:
            panels[bp] = (
                snapshot(1, bp, 0.2003, 0.30, 0.19, (0.06897,) * 10, "UNKNOWN"),
                snapshot(2, bp, 0.30024, 0.10, 0.19, (0.09872,) * 8),
                snapshot(3, bp, 0.70, 0.30, 0, (), choice=False),
            )

        result = friction(panels)
        self.assertEqual(result["0"]["frozen_any"], 0)
        self.assertEqual(result["1"]["frozen_cash"], 0)
        self.assertEqual(result["1"]["frozen_any"], 1)
        self.assertEqual(result["10"], {
            "choice": 2,
            "all_status": {"YES": 2, "NO": 0, "UNKNOWN": 1},
            "choice_status": {"YES": 1, "NO": 0, "UNKNOWN": 1},
            "frozen_cash": 1,
            "frozen_stock": 1,
            "frozen_issue": 1,
            "frozen_any": 2,
        })
        panels[10] = tuple(reversed(panels[10]))
        with self.assertRaisesRegex(ValueError, "Календарь"):
            friction(panels)


if __name__ == "__main__":
    unittest.main()
