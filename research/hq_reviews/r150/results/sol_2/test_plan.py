from fractions import Fraction as Q
from itertools import product
import json
from pathlib import Path
import subprocess
import sys
import unittest

from api import CHECKS, FEE, KEEP, audits, plan
from manage import _read, evaluate_document, read_document


HERE = Path(__file__).resolve().parent


def fixture(m=(2, 2, 0), n=(1, 1, 2), status="FULL"):
    price = (Q("0.055"), Q("0.045"), Q("0.01"))
    return dict(m=m, z=price, e=Q("0.1"), due=Q("0.75"), remaining=Q("0.80"),
                plans={"K": dict(status=status, n=n)})


class TestPlan(unittest.TestCase):
    def test_partial_and_other_source_statuses_gate_even_overrides(self):
        for source, status in (("PARTIAL", "BLOCK"), ("STOP", "BLOCK"),
                               ("UNKNOWN", "UNKNOWN"), ("INACTIVE", "INACTIVE")):
            with self.subTest(source=source):
                result = plan(dict(plans={"K": {"status": source}}, e=Q(0)), "K", (0,))
                self.assertEqual(result["status"], status)
                self.assertEqual(result["reasons"], [source])
                self.assertIsNone(result["signed"])

    def test_unknown_price_and_unconfirmed_exit(self):
        row = dict(fixture(m=(0, 0, 0), n=(0, 0, 0)), z=(None, Q("0.04"), Q("0.02")))
        self.assertEqual(plan(row, "K", (1, 0, 0))["status"], "UNKNOWN")
        self.assertEqual(plan(row, "K", (0, 0, 0))["signed"], (0, 0, 0))
        result = plan(dict(row, exit_confirmed=False), "K")
        self.assertEqual(result, dict(status="UNKNOWN", signed=None, reasons=["UNCONFIRMED_EXIT"]))

    def test_zero_package_must_meet_obligations_including_e_fee(self):
        row = dict(fixture(m=(0, 0, 0), n=(0, 0, 0)), due=Q(0), remaining=Q("0.9999"))
        self.assertEqual(plan(row, "K"), dict(status="HOLD", signed=(0, 0, 0), reasons=[]))
        row["remaining"] += Q("0.000000000001")
        self.assertEqual(plan(row, "K"), dict(status="BLOCK", signed=None, reasons=["remaining"]))

    def test_robust_formula_matches_independent_sale_and_buy_outcomes(self):
        row = fixture()
        n = row["plans"]["K"]["n"]
        _, robust = audits(row, n)
        minima = []
        free = 1 - row["e"] - sum(a * z for a, z in zip(row["m"], row["z"], strict=True))
        za, zb, zc = row["z"]
        for a, b, buy in product(range(2), range(2), range(3)):
            # a и b - независимо непроданные акции, buy - фактически купленное число
            positions = ((n[0] + a) * za, (n[1] + b) * zb, buy * zc)
            sales = (1 - a) * za + (1 - b) * zb
            capital = 1 - FEE * (row["e"] + sales + buy * zc)
            total = sum(positions)
            surviving = KEEP * (total - max(positions))
            minima.append(dict(
                free=free - (1 + FEE) * buy * zc,
                due=capital - total + surviving - row["due"],
                remaining=capital - total + (1 - FEE) * surviving - row["remaining"],
                issuer=min(capital / 10 - pos for pos in positions),
                stocks=Q(4, 5) * capital - total,
            ))
        self.assertEqual(robust.margins, {key: min(item[key] for item in minima) for key in CHECKS})

    def test_full_execution_can_pass_while_short_sale_blocks(self):
        example = evaluate_document(read_document(HERE / "examples" / "blocked.json"))
        self.assertEqual(example["status"], "BLOCK")
        self.assertEqual(example["reasons"], ["issuer"])
        self.assertIsNone(example["signed"])
        self.assertFalse(example["accounting"]["full"]["margins_usd"]["issuer"].startswith("-"))
        self.assertTrue(example["accounting"]["worst"]["margins_usd"]["issuer"].startswith("-"))

    def test_repair_keeps_sales_and_respects_open_buy_boundary(self):
        document = read_document(HERE / "examples" / "repair.json")
        raw = evaluate_document(document)
        self.assertEqual(raw["status"], "BLOCK")
        self.assertEqual(raw["reasons"], ["free"])
        self.assertIsNone(raw["signed"])
        repaired = evaluate_document(document, repair=True)
        self.assertEqual(repaired["status"], "ALLOW")
        self.assertEqual(repaired["signed"], (-1, 0, 1, 1))
        self.assertEqual(repaired["adjustment"]["first_rejected_scale"], "2/3")
        self.assertFalse(repaired["adjustment"]["upper_closed"])
        portfolio, _ = _read(document)
        self.assertEqual(plan(portfolio, "J", (2, 2, 2, 1))["reasons"], ["free"])
        self.assertEqual(repaired["accounting"]["available_before_usd"], "20")
        self.assertEqual(repaired["accounting"]["buy_reserve_usd"], "15.015")
        self.assertEqual(repaired["accounting"]["pending_receipts_usd"]["spendable_on_current_buys"], "0")
        self.assertEqual(repaired["accounting"]["pending_receipts_usd"]["confirmed_exits"], "899.1")

    def test_cli_response_and_exit_status(self):
        commands = (
            ("blocked.json", (), 2, "BLOCK"),
            ("repair.json", ("--repair-buys",), 0, "ALLOW"),
        )
        for filename, flags, code, status in commands:
            with self.subTest(filename=filename):
                result = subprocess.run(
                    [sys.executable, "-I", "-B", str(HERE / "manage.py"),
                     str(HERE / "examples" / filename), *flags],
                    capture_output=True, text=True, check=False,
                )
                self.assertEqual(result.returncode, code)
                self.assertEqual(json.loads(result.stdout)["status"], status)
