"""Авторские проверки общего набора действий и сверки денежных остатков"""

import csv
from decimal import Decimal
import io
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r41.results.sol_2 import run


class ApplyActionsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = run.inputs.ROOT
        run.verify_inputs(cls.root)
        cls.actions = run.build_actions(cls.root)

    def change(self, model, mode, **fields):
        return [row | fields if (row["model"], row["mode"]) == (model, mode) else dict(row)
                for row in self.actions]

    def assertAtomicStop(self, rows, reason):
        with patch.object(run, "_ledger_row") as apply:
            with self.assertRaisesRegex(run.Refusal, reason) as error:
                run.apply_actions(self.root, rows)
            self.assertEqual(error.exception.status, "STOP")
            apply.assert_not_called()

    def test_exact_common_csv_round_trip_and_permutation(self):
        buffer = io.StringIO(newline="")
        writer = csv.DictWriter(buffer, fieldnames=run.ACTION_FIELDS)
        writer.writeheader()
        writer.writerows(reversed(self.actions))
        buffer.seek(0)
        parsed = list(csv.DictReader(buffer))
        self.assertEqual(tuple(parsed[0]), run.ACTION_FIELDS)
        expected = run.apply_actions(self.root, self.actions)
        self.assertEqual(run.apply_actions(self.root, parsed), expected)
        self.assertEqual(len(expected), 9)
        self.assertTrue(all(tuple(row) == run.OUTPUT_FIELDS for row in expected))

    def test_strict_preserves_original_amounts_and_marks_dependent_ones_unknown(self):
        rows = [r for r in run.apply_actions(self.root, self.actions) if r["mode"] == "STRICT"]
        self.assertEqual([r["cash_before_usd"] for r in rows], ["40585.412347", "53975.476018", "40540.464605"])
        self.assertEqual([r["reserve_usd"] for r in rows], ["40147.790725", "53560.833431", "40154.312681"])
        self.assertEqual([r["unused_usd"] for r in rows], ["437.621622", "414.642587", "386.151924"])
        self.assertEqual([r["claim_usd"] for r in rows], ["68.25", "0", "64.35"])
        fields = ("claim_delta_close_usd", "credit_close_usd", "nav_delta_usd", "cash_after_close_usd",
                  "available_after_reserve_today_usd", "available_after_reserve_next_usd")
        for r in rows:
            self.assertEqual((r["status"], r["submission"]), ("STOP", "STOP"))
            self.assertTrue(all(r[key] == "UNKNOWN" for key in fields))

    def test_keep_leaves_both_spendable_balances_and_cash_unchanged(self):
        for row in run.apply_actions(self.root, self.actions):
            if row["mode"] != "KEEP":
                continue
            self.assertEqual(row["status"], "CONDITIONAL")
            self.assertEqual((row["claim_delta_close_usd"], row["credit_close_usd"], row["nav_delta_usd"]), ("0", "0", "0"))
            self.assertEqual(row["cash_after_close_usd"], row["cash_before_usd"])
            self.assertEqual((row["available_after_reserve_today_usd"], row["available_after_reserve_next_usd"]),
                             (row["unused_usd"], row["unused_usd"]))

    def test_plan_close_adds_each_claim_once_and_only_at_next_open(self):
        rows = [r for r in run.apply_actions(self.root, self.actions) if r["mode"] == "PLAN_CLOSE"]
        self.assertEqual([r["available_after_reserve_next_usd"] for r in rows], ["505.871622", "414.642587", "450.501924"])
        for row in rows:
            claim, right, credit = (Decimal(row[key]) for key in ("claim_usd", "claim_delta_close_usd", "credit_close_usd"))
            self.assertEqual((right, credit), (-claim, claim))
            self.assertEqual(credit + right, 0)
            self.assertEqual(row["nav_delta_usd"], "0")
            self.assertEqual(row["available_after_reserve_today_usd"], row["unused_usd"])
            self.assertEqual(Decimal(row["available_after_reserve_next_usd"]) - Decimal(row["unused_usd"]), claim)
            self.assertEqual((row["actual_credit"], row["actual_available"], row["submission"]),
                             ("UNKNOWN", "UNKNOWN", "STOP"))

    def test_duplicate_zero_action_gives_stop_before_any_application(self):
        zero = next(row for row in self.actions if (row["model"], row["mode"]) == ("B", "PLAN_CLOSE"))
        self.assertAtomicStop([*self.actions, dict(zero)], "duplicate_or_empty_key: actions")

    def test_missing_b_action_gives_stop_even_though_amount_is_zero(self):
        missing = [row for row in self.actions if (row["model"], row["mode"]) != ("B", "PLAN_CLOSE")]
        self.assertAtomicStop(missing, "action_coverage")

    def test_substituted_state_version_or_right_key_blocks_whole_batch(self):
        for key in ("account_sha256", "queue_sha256"):
            with self.subTest(field=key):
                self.assertAtomicStop(self.change("M", "PLAN_CLOSE", **{key: self.actions[0][key]}), "action_version")
        for key, value in (("security_id", "CUSIP.25746U109"), ("origin", "2020-02-07"),
                           ("planned_date", "2020-03-02"), ("session", "2020-03-03")):
            with self.subTest(field=key):
                self.assertAtomicStop(self.change("M", "PLAN_CLOSE", **{key: value}), "action_right_key")

    def test_premature_credit_or_availability_gives_stop(self):
        self.assertAtomicStop(self.change("H", "KEEP", credit_close_usd="68.25"), "action_amounts")
        self.assertAtomicStop(self.change("H", "PLAN_CLOSE", available_today_usd="68.25"), "action_amounts")
        self.assertAtomicStop(self.change("H", "STRICT", credit_close_usd="0"), "strict_action")

    def test_double_counting_is_refused_even_when_nav_would_balance(self):
        self.assertAtomicStop(self.change("H", "PLAN_CLOSE", available_next_usd="136.50"), "action_amounts")
        self.assertAtomicStop(self.change("H", "PLAN_CLOSE", claim_delta_close_usd="-136.50",
                                          credit_close_usd="136.50", available_next_usd="136.50"), "action_amounts")

    def test_invalid_claim_status_and_decimal_are_refused(self):
        self.assertAtomicStop(self.change("M", "PLAN_CLOSE", claim_usd="0"), "action_claim_or_status")
        self.assertAtomicStop(self.change("M", "PLAN_CLOSE", status="PASS"), "action_claim_or_status")
        self.assertAtomicStop(self.change("M", "PLAN_CLOSE", credit_close_usd="1287/20"), "invalid_decimal")
        self.assertAtomicStop(self.change("B", "KEEP", credit_close_usd=0), "action_fields")

    def test_independent_repeat_preserves_sources_and_actions(self):
        paths = (run.NOTICES, run.BOUNDARY, run.CASH)
        before = {p: (self.root / p).read_bytes() for p in paths}
        rows = [dict(row) for row in self.actions]
        self.assertEqual(run.apply_actions(self.root, rows), run.apply_actions(self.root, rows))
        self.assertEqual(rows, self.actions)
        self.assertEqual({p: (self.root / p).read_bytes() for p in paths}, before)


if __name__ == "__main__":
    unittest.main()
