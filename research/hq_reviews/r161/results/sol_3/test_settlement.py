"""Авторские проверки на вымышленных состояниях и денежных границах"""

from math import fsum
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r161.feed import DELTA
from api import RATES, settlement
from run import Stop, illustration, money, transitions


def sample(rate, day=1, status="YES", sales=0.30):
    fee, cash = 0.001, 0.01
    hold = ((1 - cash - sales) / 10,) * 10
    total = (0.8 * (1 - fee * sales) - fsum(hold)) / (1 + 0.8 * fee)
    p = min(total, (cash + rate / 100 * (1 - fee) * sales) / (1 + fee))
    return dict(day=day, end=day + 1, ready=True, rho_pct=rate, slip_bp=0, status=status,
                c=hold, e=sales, hold=hold, caps=(total / 10,) * 10, total=total,
                a=fee, b=fee, cash=cash, sales=sales, budget=p, A=1 - fee * (p + sales),
                choice=p < total)


class SettlementTests(unittest.TestCase):
    def test_summary_keeps_unknown_and_counts_full_only_on_active_dates(self):
        panels = {
            k: (
                dict(ready=True, total=.1, budget=.05, choice=True, status="UNKNOWN"),
                dict(ready=True, total=.1, budget=.1, choice=False, status="YES"),
                dict(ready=False, total=0, budget=0, choice=False, status="YES"),
            )
            for k in RATES
        }
        result = settlement(panels)
        self.assertEqual(list(result), list(map(str, RATES)))
        self.assertEqual(result["0"], dict(
            choice=1, all_status={"YES": 2, "NO": 0, "UNKNOWN": 1},
            choice_status={"YES": 0, "NO": 0, "UNKNOWN": 1}, full=1,
        ))

    def test_adjacent_transitions_and_unique_dates(self):
        a = ("YES", "NO", "YES", "YES", "YES")
        b = ("YES", "NO", "YES", "NO", "YES")
        c = ("UNKNOWN", "YES", "UNKNOWN", "YES", "YES")
        panels = {
            k: (sample(k, 1, a[i]), sample(k, 2, b[i], sales=.90),
                sample(k, 3, c[i], sales=.90))
            for i, k in enumerate(RATES)
        }
        steps, unique = transitions(panels)
        self.assertEqual([x["lost"] for x in steps], [2, 0, 1, 0])
        self.assertEqual([x["restored"] for x in steps], [0, 2, 0, 1])
        self.assertEqual([x["unknown"] for x in steps], [1, 1, 1, 0])
        self.assertEqual([x["newly_full"] for x in steps], [0, 1, 0, 2])
        self.assertEqual([x["restored_at_full"] for x in steps], [0, 1, 0, 1])
        self.assertEqual(unique, dict(lost=2, restored=2, both=2, restored_at_full=2))
        self.assertGreater(steps[0]["budget_up"], 0)
        self.assertEqual(steps[0]["budget_up"], steps[0]["fee_up"])

    def test_future_receipt_cannot_fund_the_current_purchase(self):
        row = sample(0)
        row["budget"] = row["total"]
        row["A"] = 1 - row["a"] * row["budget"] - row["b"] * row["sales"]
        with self.assertRaisesRegex(Stop, "доступной кассы"):
            money(row, 0)

    def test_keeps_sales_and_alignment_fixed(self):
        panels = {k: (sample(k),) for k in RATES}
        panels[25] = (sample(25, sales=.31),)
        with self.assertRaisesRegex(Stop, "изменились продажи"):
            transitions(panels)
        panels[25] = (sample(25, day=2),)
        with self.assertRaises(Stop):
            transitions(panels)

    def test_higher_budget_can_create_conflict_and_full_restores_agreement(self):
        low, middle, high = illustration()
        self.assertLess(low[1], middle[1])
        self.assertLess(middle[1], high[1])
        self.assertLess(low[2], DELTA)
        self.assertGreater(middle[2], DELTA)
        self.assertEqual(high[2], 0)
        self.assertAlmostEqual(low[1], sample(0)["budget"])
        self.assertAlmostEqual(high[1], sample(50)["total"])
