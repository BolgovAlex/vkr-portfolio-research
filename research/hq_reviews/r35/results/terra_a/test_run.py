"""Проверки сборки на независимых искусственных состояниях"""

import copy
import json
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frontier
import loader
import run


def item():
    return {"model": "H", "signal": "2020-02-28", "security_id": "TEST.ID", "symbol": "TEST",
            "shares": 2, "mark_usd": "100.00", "mark_value": Fraction(100),
            "sell_limit_cents": 9500, "authorization": "NOT_GRANTED"}


class BuildTests(unittest.TestCase):
    def test_complete_integer_grid_and_three_signal_prices(self):
        curve, summary = run.build_tables([item()])
        self.assertEqual([r["first_shares"] for r in curve], [0, 1, 2])
        self.assertEqual(curve[0]["status"], "IMPOSSIBLE")
        self.assertEqual([r["assumed_first_price_usd"] for r in summary],
                         [Fraction(100), Fraction(10001, 100), Fraction(9999, 100)])
        self.assertEqual(len(summary), 3)
        self.assertTrue(all(r["authorization"] == "NOT_GRANTED" and
                            r["actual_first_price"] == r["actual_depth"] == r["actual_execution"] == r["actual_slippage"] == "UNKNOWN"
                            for r in curve + summary))

    def test_independent_witness_rejects_tampering(self):
        q, s, limit = 2, Fraction(100), Fraction(95)
        correct = frontier.boundary(q, s, limit, 1)
        run.validate_boundary(q, s, limit, 1, correct)
        wrong = copy.deepcopy(correct)
        wrong["min_cents"] += 1
        with self.assertRaises(loader.Stop):
            run.validate_boundary(q, s, limit, 1, wrong)
        current = frontier.at_price(q, s, limit, s)
        run.validate_at_price(q, s, limit, s, current)
        current["min_k"] -= 1
        with self.assertRaises(loader.Stop):
            run.validate_at_price(q, s, limit, s, current)

    def test_insufficient_depth_does_not_claim_full_guarantee(self):
        cases = {r["case"]: r for r in run.synthetic_cases()}
        self.assertLessEqual(cases["short_one_share"]["conditional_full_loss_bps"], 10)
        self.assertEqual(cases["short_one_share"]["full_order_guarantee_status"], "NOT_PROVEN")
        self.assertEqual(cases["unknown_total_depth"]["full_order_guarantee_status"], "UNKNOWN")
        self.assertEqual(cases["conditional_full_within_cap"]["full_order_guarantee_status"], "CONDITIONAL_WITHIN_10_BPS")
        self.assertEqual(cases["conditional_full_above_cap"]["full_order_guarantee_status"], "CONDITIONAL_ABOVE_10_BPS")

    def test_absent_input_stops_with_key_and_fe_unchanged(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "out"
            with self.assertRaises(loader.Stop):
                run.main(temp, out)
            status = json.loads((out / "summary.json").read_text())
            issue = (out / "issues.csv").read_text()
            self.assertEqual((status["code_status"], status["account_transition"]),
                             ("STOP", "STOP_FE_UNPROVED_DUE_PAYMENT"))
            self.assertIn(loader.LIMITS, issue)
            self.assertFalse((out / "frontier.csv").exists())
            self.assertFalse((out / "input_hashes.csv").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
