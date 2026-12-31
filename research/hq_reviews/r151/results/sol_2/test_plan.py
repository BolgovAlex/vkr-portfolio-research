from copy import deepcopy
from fractions import Fraction as Q
import json
from pathlib import Path
import subprocess
import sys
import unittest

from api import feed, plan
from manage import ARM, _read, evaluate_document, read_document


HERE = Path(__file__).resolve().parent


def example(name):
    return read_document(HERE / "examples" / f"{name}.json")


class TestCommand(unittest.TestCase):
    def test_partial_account_signs_only_known_positions(self):
        row, d, _, _ = _read(example("conditional"))
        before = deepcopy(row)
        result = plan(row, ARM, d)
        self.assertEqual(row, before)
        self.assertEqual(row["plans"][ARM]["status"], "UNKNOWN")
        self.assertEqual(result, dict(status="CONDITIONAL", signed=(None, 0, 4, None)))
        self.assertEqual(result["signed"], feed.signed(row, row["plans"][ARM]["n"]))
        report = evaluate_document(example("conditional"))
        self.assertEqual(report["accounting"]["capital_range_before_costs_usd"], ["993", "1007"])
        self.assertEqual(report["accounting"]["cash_before_buys_usd"], "850")
        self.assertEqual(report["accounting"]["buy_reserve_usd"], "40.04")
        self.assertEqual(report["accounting"]["expected_receipts_usd"]["spendable_on_current_buys"], "0")

    def test_mixed_issuer_corner_blocks_while_both_parallel_corners_pass(self):
        doc = example("blocked")
        row, d, _, _ = _read(doc)
        large = max(row["frozen"])
        fee = feed.F * (Q("0.04") + row["e"])
        for sign in (-1, 1):
            net = 1 + sign * d * row["C"] - fee
            self.assertGreater(net / 10 - (1 + sign * d) * large, 0)
        report = evaluate_document(doc)
        self.assertEqual(report["status"], "BLOCK")
        self.assertEqual(report["reasons"], ["issuer"])
        self.assertEqual(report["accounting"]["margins_usd"]["issuer"], "-0.444")
        self.assertIsNone(report["signed"])

    def test_missing_nominal_does_not_replace_confirmed_zero(self):
        doc = example("conditional")
        doc["positions"][0].pop("frozen_value_usd")
        report = evaluate_document(doc)
        self.assertEqual(report["status"], "UNKNOWN")
        self.assertEqual(report["reasons"], ["UNKNOWN_FROZEN_VALUE"])
        self.assertIsNone(report["signed"])
        unknown, zero = report["frozen_positions"]
        self.assertEqual(unknown["status"], "NO_AMOUNT")
        self.assertIsNone(unknown["base_value_usd"])
        self.assertEqual(zero["status"], "CONFIRMED_ZERO")
        self.assertEqual(zero["base_value_usd"], "0")

    def test_evidence_gates_stop_before_giving_any_signed_orders(self):
        tests = {
            "exit_confirmed": "UNCONFIRMED_EXIT",
            "proceeds_by_next_mark_confirmed": "UNCONFIRMED_PROCEEDS_DATE",
            "liquidation_assumed": "UNCONFIRMED_LIQUIDATION",
        }
        for field, reason in tests.items():
            with self.subTest(field=field):
                report = evaluate_document(dict(example("conditional"), **{field: False}))
                self.assertEqual((report["status"], report["reasons"], report["signed"]),
                                 ("UNKNOWN", [reason], None))
        no_sales = evaluate_document(dict(example("conditional"), exit_usd="0",
                                          exit_confirmed=False, proceeds_by_next_mark_confirmed=False))
        self.assertEqual(no_sales["status"], "CONDITIONAL")

    def test_override_can_hold_but_cannot_trade_the_frozen_issue(self):
        row, d, _, _ = _read(example("conditional"))
        self.assertEqual(plan(row, ARM, d, row["m"]), dict(status="HOLD", signed=(None, 0, 0, None)))
        self.assertEqual(plan(row, ARM, d, (1, 3, 0, 0)), dict(status="BLOCK", signed=None))

    def test_no_frozen_positions_reproduces_r150_margins(self):
        doc = example("conditional")
        doc["positions"] = [p for p in doc["positions"] if p["price_usd"] is not None]
        row, _, _, _ = _read(doc)
        n = row["plans"][ARM]["n"]
        results = feed.scores(row, n, Q(0))
        remaining = min(results.pop("past"), results.pop("current"))
        previous = feed.old.scores(dict(row, remaining=max(row["past"], feed.KEEP)), n)
        self.assertEqual(dict(results, remaining=remaining), previous)

    def test_cli_examples_exit_and_json(self):
        for name, code, status in (("conditional", 0, "CONDITIONAL"), ("blocked", 2, "BLOCK")):
            with self.subTest(name=name):
                output = subprocess.run(
                    [sys.executable, "-I", "-B", str(HERE / "manage.py"),
                     str(HERE / "examples" / f"{name}.json")],
                    capture_output=True, text=True, check=False,
                )
                self.assertEqual(output.returncode, code)
                self.assertEqual(json.loads(output.stdout)["status"], status)
