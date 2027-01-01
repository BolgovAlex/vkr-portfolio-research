"""Авторские проверки на вымышленных решениях и целых центах"""

from fractions import Fraction
from pathlib import Path
import subprocess
import sys
import unittest

from api import CENTS, LIMIT, cash, risk, transfer
from run import BOOKS, ORIGINS, Stop, report


def artificial_row(zi=1, zr=Fraction(2, 3), q=Fraction(3, 8)):
    return dict(z_i=zi, z_r=zr, q_max=q)


class CashTests(unittest.TestCase):
    def test_one_cent_switches_the_exact_verdict(self):
        row = artificial_row()
        r, reserve = transfer(row["z_r"])
        ceiling, rest = transfer(row["z_r"], round_up=True)
        self.assertEqual((r, reserve), (6_666_666, 3_333_334))
        self.assertEqual((ceiling, rest), (6_666_667, 3_333_333))
        self.assertEqual(risk(r, row["q_max"]), (Fraction(9_999_999, 40_000_000),
                                                Fraction(9_999_999, 400)))
        self.assertLess(risk(r, row["q_max"])[0], LIMIT)
        self.assertGreater(risk(ceiling, row["q_max"])[0], LIMIT)
        self.assertEqual(cash((row,)), dict(changed_cents=1, over_i=1, over_r=0, ceil_over=1))

    def test_zero_full_and_exact_cent(self):
        self.assertEqual(transfer(0), (0, CENTS))
        self.assertEqual(transfer(1), (CENTS, 0))
        self.assertEqual(transfer(0, round_up=True), (0, CENTS))
        self.assertEqual(transfer(1, round_up=True), (CENTS, 0))
        z, q = Fraction(4, 5), Fraction(5, 16)
        self.assertEqual(transfer(z), transfer(z, round_up=True))
        self.assertEqual(risk(transfer(z)[0], q), (LIMIT, 25_000))
        cases = (artificial_row(0, 0, q), artificial_row(1, 1, LIMIT), artificial_row(z, z, q))
        self.assertEqual(cash(cases), dict(changed_cents=0, over_i=0, over_r=0, ceil_over=0))

    def test_floor_can_remove_continuous_breach(self):
        row = artificial_row(zi=Fraction(2, 3) + Fraction(1, 10 * CENTS))
        self.assertGreater(row["z_i"] * row["q_max"], LIMIT)
        self.assertEqual(transfer(row["z_i"]), transfer(row["z_r"]))
        counts = cash((row,))
        self.assertEqual(counts, dict(changed_cents=0, over_i=0, over_r=0, ceil_over=1))

        rows = tuple({"t": t, **row} for t in ORIGINS)
        summary, rescued = report(dict.fromkeys(BOOKS, rows))
        self.assertEqual(set(summary), {"books"})
        for book in BOOKS:
            self.assertEqual(rescued[book], 199)
            self.assertEqual(summary["books"][book],
                             dict(changed_cents=0, over_i=0, over_r=0, ceil_over=199))

    def test_tiny_exact_differences(self):
        tiny = Fraction(1, 1 << 18000)
        bound = Fraction(2, 5)
        self.assertEqual(transfer(bound - tiny)[0], 3_999_999)
        self.assertEqual(transfer(bound + tiny, round_up=True)[0], 4_000_001)
        row = artificial_row(1, 1, LIMIT + tiny)
        self.assertEqual(cash((row,))["over_i"], 1)

    def test_refuses_bad_input_and_contradiction(self):
        with self.assertRaises(ValueError):
            transfer(0.5)
        with self.assertRaises(ValueError):
            cash((artificial_row(q=0.25),))
        with self.assertRaises(ValueError):
            cash((artificial_row(0, 1),))
        with self.assertRaises(Stop):
            report(dict.fromkeys(BOOKS, ()))
        rows = tuple({"t": t, **artificial_row(1, 1, Fraction(3, 8))} for t in ORIGINS)
        with self.assertRaises(Stop):
            report(dict.fromkeys(BOOKS, rows))

    def test_demo_command(self):
        script = Path(__file__).with_name("app.py")
        completed = subprocess.run(
            [sys.executable, "-I", "-B", str(script), "--demo"],
            check=True, capture_output=True, text=True,
        )
        output = completed.stdout
        self.assertIn("TEST", output)
        self.assertIn("Брокерское подключение отсутствует", output)
        self.assertIn("66 666,66 USD | остаток 33 333,34 USD", output)
        self.assertIn("24 999,99750 USD | ЛИМИТ СОБЛЮДЕН", output)
        self.assertIn("25 000,00125 USD | ПРЕВЫШЕНИЕ ЛИМИТА", output)
