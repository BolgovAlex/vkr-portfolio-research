"""Контроли приложения по правам, датам и привязке выписки B."""

import json
import unittest
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from terra_appendix import (
    B_PROTOCOL_SHA,
    Payment,
    check_event,
    load_t2_book,
    payment_delta,
)

ISSUE = "synthetic-security"
EX = "2019-04-17"
FINAL = "2019-05-01"
SCHEDULE = {"2019-03-29": "2019-04-01", "2019-04-30": FINAL}


def event_check(
    *,
    rate="0.175",
    pay="2019-05-03",
    qty="1000",
    modeled_rate=None,
    credit=None,
    primary_scope="amount_record_scheduled_pay",
    source_limit="",
):
    quantity = Decimal(qty)
    positions = {ISSUE: quantity} if quantity else {}
    claims = {}
    if modeled_rate is not None:
        claims[EX, ISSUE] = {
            "claim_id": f"{EX}/{ISSUE}",
            "payable_on": pay,
            "units_at_entitlement": qty,
            "rate_usd_per_share": modeled_rate,
            "accrued_usd": str(quantity * Decimal(modeled_rate)),
            "modeled_credit": credit,
            "first_available_open": "AFTER_TERMINAL" if credit else None,
        }
    proof = ({EX: positions}, {EX: positions}, claims, {})
    return check_event(
        "2018-04-30/0/kelly/base",
        "1" * 64,
        {
            "ex_date": EX,
            "security_id": ISSUE,
            "ticker": "TOY",
            "scheduled_pay_date": pay,
            "amount_usd_per_nominal_share": rate,
            "source_layer": "synthetic",
        },
        {"primary_scope": primary_scope, "special_limit": source_limit},
        (proof, [EX, "2019-04-30", FINAL], {}),
        SCHEDULE,
        "",
    )


class Appendix(unittest.TestCase):
    def test_credit_after_terminal_trades_is_never_available_for_those_trades(self):
        row = event_check(
            rate="0.37",
            pay=FINAL,
            modeled_rate="0.37",
            credit=FINAL,
            primary_scope="amount_declared_for_2019_Q1_only",
        )
        self.assertEqual(row["status"], "MATCH_MODEL")
        self.assertEqual(row["book_accrued_usd"], "370.00")
        self.assertEqual(row["modeled_credit"], FINAL)
        self.assertEqual(row["first_available_open"], "AFTER_TERMINAL")
        self.assertEqual(row["source_status"], "UNKNOWN")
        self.assertEqual(Decimal(row["conditional_delta_nav_usd"]), 0)
        self.assertEqual(Decimal(row["conditional_delta_available_cash_usd"]), -370)
        self.assertEqual(Decimal(row["conditional_delta_R_usd"]), 370)
        self.assertEqual(Decimal(row["conditional_delta_stress_loss_usd"]), 370)
        self.assertEqual(row["conditional_policy_effect"], "SAME_INPUTS")

    def test_added_unpaid_right_changes_signal_nav_without_increasing_loss(self):
        row = event_check(primary_scope="scheduled_in_SEC_no_account_credit")
        self.assertEqual(row["status"], "MODEL_DIFFERENCE")
        self.assertEqual(row["registered_modeled_credit"], "UNPAID_AT_TERMINAL")
        self.assertEqual(Decimal(row["delta_nav_usd"]), 175)
        self.assertEqual(Decimal(row["delta_R_usd"]), 175)
        self.assertEqual(Decimal(row["delta_stress_loss_usd"]), 0)
        self.assertEqual(row["first_earlier_input_change"], "2019-04-30")
        self.assertEqual(row["first_changed_input_fields"], "NAV")
        self.assertEqual(row["policy_effect"], "UNKNOWN")

    def test_model_and_conflicting_nominal_rate_are_reported_separately(self):
        row = event_check(
            rate="0.15",
            pay="2019-06-03",
            modeled_rate="0.15",
            source_limit="0.1385_vs_2019_annual_report_0.15_per_share",
        )
        self.assertEqual(row["status"], "MATCH_MODEL")
        self.assertEqual(Decimal(row["delta_nav_usd"]), 0)
        self.assertEqual(row["source_status"], "UNKNOWN")
        self.assertEqual(Decimal(row["conditional_delta_nav_usd"]), Decimal("-11.50"))
        self.assertEqual(Decimal(row["conditional_delta_R_usd"]), Decimal("-11.50"))
        self.assertEqual(Decimal(row["conditional_delta_stress_loss_usd"]), 0)

    def test_previous_payment_can_change_cash_at_signal_or_trade(self):
        old = Payment(EX, Decimal(25), FINAL)
        same_signal = Payment(EX, Decimal(25), "2019-04-30")
        result = payment_delta(old, same_signal, SCHEDULE)
        self.assertEqual(result["first_earlier_input_change"], "2019-04-30")
        self.assertEqual(result["first_input_type"], "signal_close")
        self.assertEqual(result["first_changed_input_fields"], "C")
        result = payment_delta(old, same_signal, {"2019-04-29": FINAL})
        self.assertEqual(result["first_earlier_input_change"], FINAL)
        self.assertEqual(result["first_input_type"], "execution_open")

    def test_zero_pretrade_units_remain_zero_under_source_disagreement(self):
        row = event_check(
            rate="0.15",
            qty="0",
            source_limit="0.1385_vs_2019_annual_report_0.15_per_share",
        )
        self.assertEqual(row["status"], "NO_ENTITLEMENT")
        self.assertEqual(row["source_status"], "NOT_APPLICABLE")
        self.assertEqual(Decimal(row["delta_stress_loss_usd"]), 0)

    def test_matching_hash_cannot_bind_witness_from_different_key(self):
        key = "2018-04-30/0/kelly/base"
        trace = b"{}"
        digest = sha256(trace).hexdigest()
        wire = json.dumps(
            {
                "key": "2018-04-30/0/kelly/pair_12",
                "trace_sha256": digest,
            }
        ).encode()
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            attempt = root / "01-2018-04-30-0-kelly-base/attempt-001"
            attempt.mkdir(parents=True)
            (attempt / "trace.json").write_bytes(trace)
            (attempt / "witness.json").write_bytes(wire)
            (attempt / "result.json").write_text(
                json.dumps(
                    {
                        "status": "PASS",
                        "ordinal": 1,
                        "key": key,
                        "trace_sha256": digest,
                        "expected_trace_sha256": digest,
                        "witness_sha256": sha256(wire).hexdigest(),
                        "protocol_sha256": B_PROTOCOL_SHA,
                        "adapter_commit": "a" * 40,
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "Подмена ключа"):
                load_t2_book(root, 1, key, digest, SCHEDULE)


if __name__ == "__main__":
    unittest.main()
