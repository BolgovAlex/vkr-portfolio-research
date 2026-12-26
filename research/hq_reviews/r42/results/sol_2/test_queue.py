"""Авторские проверки полного пакета прав и отказа до расчета баланса."""

from copy import deepcopy
import csv
from decimal import Decimal
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import sys


ROOT = Path(__file__).resolve().parents[5]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from research.hq_reviews.r42.results.sol_2 import run as sol2


FE = "CUSIP.337932107"


class QueueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with (ROOT / sol2.PRIOR).open(encoding="utf-8", newline="") as stream:
            prior = list(csv.DictReader(stream))
        with (ROOT / sol2.ACTIONS).open(encoding="utf-8", newline="") as stream:
            actions = list(csv.DictReader(stream))
        cls.fixture = []
        for act in actions:
            for claim in prior:
                if claim["model"] != act["model"]:
                    continue
                fe = claim["symbol"] == "FE"
                state = "PRESERVE"
                if fe and act["mode"] == "STRICT":
                    state = "STOP"
                if fe and act["mode"] == "PLAN_CLOSE":
                    state = "CLOSE"
                cls.fixture.append(dict(
                    model=claim["model"], mode=act["mode"], security_id=claim["security_id"],
                    origin=claim["origin"], planned_date=claim["planned_date"],
                    amount_usd=claim["amount_usd"], account_sha256=act["account_sha256"],
                    queue_sha256=act["queue_sha256"], action=state,
                    credit_close_usd=act["credit_close_usd"] if fe else "0",
                    available_today_usd=act["available_today_usd"] if fe else "0",
                    available_next_usd=act["available_next_usd"] if fe else "0",
                ))

    def setUp(self):
        self.rows = deepcopy(self.fixture)

    def fe(self, model, mode):
        return next(row for row in self.rows if (
            row["model"], row["mode"], row["security_id"]
        ) == (model, mode, FE))

    def assert_rejected(self, rows, message=None):
        original = deepcopy(rows)
        with patch.object(sol2, "_balance", side_effect=AssertionError("partial balance")) as balance:
            if message is None:
                with self.assertRaises(ValueError):
                    sol2.apply_queue(ROOT, rows)
            else:
                with self.assertRaisesRegex(ValueError, message):
                    sol2.apply_queue(ROOT, rows)
            balance.assert_not_called()
        self.assertEqual(rows, original)

    def test_complete_queue_and_exact_balances(self):
        self.assertEqual(len(self.rows), 54)
        result = sol2.apply_queue(ROOT, self.rows)
        self.assertEqual(self.rows, self.fixture)
        self.assertEqual(len(result), 9)
        before = {"H": "86.3", "B": "23.75", "M": "82.4"}
        after = {"H": "18.05", "B": "23.75", "M": "18.05"}
        opening = {"H": "505.871622", "B": "414.642587", "M": "450.501924"}
        for row in result:
            model, mode = row["model"], row["mode"]
            self.assertEqual(row["rights_before_count"], "6")
            self.assertEqual(row["rights_before_usd"], before[model])
            self.assertEqual(row["submission"], "STOP")
            self.assertEqual(row["actual_credit"], "UNKNOWN")
            self.assertEqual(row["actual_available"], "UNKNOWN")
            cash = Decimal(row["cash_before_usd"])
            reserve = Decimal(row["reserve_usd"])
            self.assertEqual(cash - reserve, Decimal(row["unused_usd"]))
            if mode == "STRICT":
                self.assertEqual(row["status"], "STOP")
                for field in (
                    "rights_after_count", "rights_after_usd", "cash_after_close_usd",
                    "available_after_reserve_today_usd", "available_after_reserve_next_usd",
                    "nav_delta_usd",
                ):
                    self.assertEqual(row[field], "UNKNOWN")
                continue
            self.assertEqual(row["status"], "CONDITIONAL")
            self.assertEqual(row["nav_delta_usd"], "0")
            self.assertEqual(row["available_after_reserve_today_usd"], row["unused_usd"])
            self.assertEqual(
                cash + Decimal(row["rights_before_usd"]),
                Decimal(row["cash_after_close_usd"]) + Decimal(row["rights_after_usd"]),
            )
            if mode == "KEEP":
                self.assertEqual(row["rights_after_count"], "6")
                self.assertEqual(row["rights_after_usd"], before[model])
                self.assertEqual(row["cash_after_close_usd"], row["cash_before_usd"])
                self.assertEqual(row["available_after_reserve_next_usd"], row["unused_usd"])
            else:
                self.assertEqual(row["rights_after_count"], "5")
                self.assertEqual(row["rights_after_usd"], after[model])
                self.assertEqual(row["available_after_reserve_next_usd"], opening[model])

    def test_last_row_refuses_early_availability_before_any_balance(self):
        row = self.fe("H", "PLAN_CLOSE")
        self.rows.remove(row)
        row["available_today_usd"] = "68.25"
        self.rows.append(row)
        self.assert_rejected(self.rows, "available_today_usd")

    def test_zero_fe_is_mandatory_in_each_mode(self):
        for mode in ("STRICT", "KEEP", "PLAN_CLOSE"):
            with self.subTest(mode=mode):
                missing = self.fe("B", mode)
                self.assertEqual(missing["amount_usd"], "0")
                self.assert_rejected([row for row in self.rows if row is not missing], "missing=1")

    def test_reordering_rows_and_dict_fields_keeps_result(self):
        expected = sol2.apply_queue(ROOT, self.rows)
        reordered = [dict(reversed(tuple(row.items()))) for row in reversed(self.rows)]
        self.assertEqual(sol2.apply_queue(ROOT, reordered), expected)

    def test_replay_from_original_and_refuse_second_close(self):
        first = sol2.apply_queue(ROOT, self.rows)
        self.assertEqual(sol2.apply_queue(ROOT, self.rows), first)
        self.assertEqual(self.rows, self.fixture)
        # Повтор CLOSE вместо другого права сохраняет размер пакета
        self.rows[-1] = self.fe("H", "PLAN_CLOSE").copy()
        self.assert_rejected(self.rows, "duplicate")

    def test_post_close_version_is_refused_even_for_zero_fe(self):
        for row in self.rows:
            if row["model"] == "B" and row["mode"] == "PLAN_CLOSE":
                row["queue_sha256"] = "f" * 64
        self.assert_rejected(self.rows, "queue_sha256")

    def test_foreign_account_version_is_refused(self):
        self.fe("B", "KEEP")["account_sha256"] = self.fe("H", "KEEP")["account_sha256"]
        self.assert_rejected(self.rows, "account_sha256")

    def test_unrelated_right_cannot_close_even_at_zero(self):
        row = next(row for row in self.rows if (
            row["model"] == "H" and row["mode"] == "PLAN_CLOSE"
            and row["security_id"] != FE and Decimal(row["amount_usd"]) == 0
        ))
        row["action"] = "CLOSE"
        self.assert_rejected(self.rows, "action")

    def test_right_key_and_amount_are_fixed(self):
        row = self.rows[-1]
        for field in ("security_id", "origin", "planned_date"):
            with self.subTest(field=field):
                original = row[field]
                row[field] = "foreign"
                self.assert_rejected(self.rows, "queue keys")
                row[field] = original
        row["amount_usd"] = "1"
        self.assert_rejected(self.rows, "amount_usd")

    def test_invalid_strict_action_or_cash_is_refused(self):
        row = self.fe("B", "STRICT")
        row["action"] = "PRESERVE"
        self.assert_rejected(self.rows, "action")
        row["action"] = "STOP"
        row["credit_close_usd"] = "0"
        self.assert_rejected(self.rows, "credit_close_usd")

    def test_doubled_credit_is_refused(self):
        row = self.fe("H", "PLAN_CLOSE")
        row.update(credit_close_usd="136.50", available_next_usd="136.50")
        self.assert_rejected(self.rows, "credit_close_usd")

    def test_decimal_values_and_row_schema(self):
        row = self.fe("H", "PLAN_CLOSE")
        expected = sol2.apply_queue(ROOT, self.rows)
        row["amount_usd"] = "68.2500"
        self.assertEqual(sol2.apply_queue(ROOT, self.rows), expected)
        for value in ("273/4", "6.825e1", "NaN", 68.25):
            with self.subTest(value=value):
                row["amount_usd"] = value
                self.assert_rejected(self.rows)
        row["amount_usd"] = "68.25"
        row.pop("queue_sha256")
        self.assert_rejected(self.rows, "invalid queue fields")

    def test_changed_input_hash_leaves_output_absent(self):
        pins = json.loads((sol2.HERE / "input_pins.json").read_text(encoding="utf-8"))["files"]
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            for name in pins:
                target = root / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes((ROOT / name).read_bytes())
            with (root / sol2.CASH).open("ab") as stream:
                stream.write(b"\n")
            output = root / "out"
            with self.assertRaisesRegex(ValueError, "input_hash"):
                sol2.run(root, output)
            self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
