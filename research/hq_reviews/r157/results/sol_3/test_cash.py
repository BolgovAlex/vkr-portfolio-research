"""Авторские проверки на вымышленных путях и долях"""

from fractions import Fraction as Q
from pathlib import Path
import subprocess
import sys
import unittest

from api import CENTS, cash, transfer
from app import LIMIT, SMOOTH, VOLATILE, drawdown, marks, scenario_cap
from run import BOOKS, ORIGINS, Stop, report


def made_up(r=1, s=1, d=Q(4, 5), cap=Q(4, 5)):
    return dict(z_r=r, z_s=s, z_d=d, cap_d=cap)


class CashTests(unittest.TestCase):
    def test_exact_limit_and_one_cent(self):
        cap = scenario_cap(VOLATILE)
        self.assertEqual(cap, Q(4, 5))
        amount, reserve = transfer(cap)
        self.assertEqual((amount, reserve), (8_000_000, 2_000_000))
        values = marks(VOLATILE, amount)
        self.assertEqual(values[0], CENTS)
        self.assertEqual(values[1] - values[2], 3_500_000)
        self.assertEqual(drawdown(values), (1, 2, 4, LIMIT))
        self.assertGreater(drawdown(marks(VOLATILE, amount + 1)).depth, LIMIT)
        self.assertEqual(cash((made_up(),)), dict(changed=1, peak=1, over_r=1, over_d=0, cent=1))

    def test_zero_and_full_preserve_cash(self):
        for fraction, parts in ((0, (0, CENTS)), (1, (CENTS, 0))):
            self.assertEqual(transfer(fraction), parts)
            self.assertEqual(sum(parts), CENTS)
            self.assertEqual(marks(SMOOTH, parts[0])[0], CENTS)
        self.assertEqual(scenario_cap(SMOOTH), 1)
        full = made_up(1, 1, 1, 1)
        self.assertEqual(cash((full,)), dict(changed=0, peak=0, over_r=0, over_d=0, cent=0))

    def test_one_more_cent_can_still_equal_the_limit(self):
        cap = Q(4, 5)
        z = cap - Q(1, CENTS)
        self.assertEqual(transfer(z)[0] + 1, transfer(cap)[0])
        self.assertEqual(cash((made_up(z, z, z, cap),))["cent"], 0)

    def test_rounding_can_hide_subcent_reductions(self):
        cap = Q(4, 5)
        tiny = Q(1, 1 << 18000)
        almost = cap + tiny
        self.assertEqual(transfer(cap - tiny)[0], 7_999_999)
        row = made_up(almost, almost, cap, cap)
        self.assertEqual(cash((row,)), dict(changed=0, peak=0, over_r=0, over_d=0, cent=1))
        start_only = made_up(1, cap, cap, cap)
        self.assertEqual(cash((start_only,)), dict(changed=1, peak=0, over_r=1, over_d=0, cent=1))

    def test_same_terminal_value_different_drawdown(self):
        rough, smooth = marks(VOLATILE, CENTS), marks(SMOOTH, CENTS)
        self.assertEqual(len(rough), 13)
        self.assertEqual(rough[-1], smooth[-1])
        self.assertEqual(drawdown(rough).depth, Q(7, 24))
        self.assertEqual(drawdown(smooth).depth, 0)
        self.assertIsNone(drawdown(rough[:4]).recovery_at)

    def test_report_counts_and_rejects_invalid_order(self):
        rows = tuple({"t": t, **made_up()} for t in ORIGINS)
        output = report(dict.fromkeys(BOOKS, rows))
        self.assertEqual(set(output), {"books"})
        for value in output["books"].values():
            self.assertEqual(value, dict(changed=199, peak=199, over_r=199, over_d=0, cent=199))
        with self.assertRaises(Stop):
            report(dict.fromkeys(BOOKS, rows[:-1]))
        broken = (dict(t=60, **made_up(d=1)),) + rows[1:]
        with self.assertRaises(Stop):
            report(dict.fromkeys(BOOKS, broken))

    def test_demo_command(self):
        app = Path(__file__).with_name("app.py")
        completed = subprocess.run(
            [sys.executable, "-I", "-B", str(app), "--demo"],
            check=True, capture_output=True, text=True,
        )
        output = completed.stdout
        self.assertIn("TEST", output)
        self.assertIn("Брокерское подключение отсутствует", output)
        self.assertIn("80 000,00 USD (80,00%)", output)
        self.assertIn("35 000,00 USD или 25,00% от пика | ЛИМИТ СОБЛЮДЕН", output)
        self.assertIn("месяц 4, через 2 месяца после дна", output)
        self.assertIn("80 000,01 USD", output)
        self.assertIn("25,0000022321% | ПРЕВЫШЕНИЕ ЛИМИТА", output)
