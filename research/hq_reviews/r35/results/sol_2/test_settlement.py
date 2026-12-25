"""Авторские проверки платежа и неизменности отказанного перехода"""

from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger
from research.hq_reviews.r35.fixtures import encode
from research.hq_reviews.r35.results.sol_2 import run, settlement


class SettlementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        settlement.verify_inputs()
        cls.demo = settlement.load_demo()
        cls.cases = {case["right"]["model"]: case for case in cls.demo["cases"]}

    def assertRefused(self, result, status, reason):
        self.assertEqual((result["status"], result["reason"]), (status, reason))
        self.assertEqual((result["scope"], result["authorization"]), ("SYNTHETIC", "NOT_GRANTED"))
        self.assertNotIn("payment", result)
        self.assertEqual(result["before"], result["after"])
        if result["after"] is not None:
            ledger.restore(result["after"], None)

    def test_exact_provider_inputs_and_ledger_conservation(self):
        for model, before_rights, final_cash in (("H", "12.5", "112.5"), ("B", "0", "100"), ("M", "7.25", "107.25")):
            with self.subTest(model=model):
                case = self.cases[model]
                provider = Mock(side_effect=run.control_provider)
                result = settlement.check(case, provider)
                provider.assert_called_once_with(case["right"], encode(case["notice"]), case["notice_sha256"])
                self.assertEqual((result["status"], result["scope"], result["authorization"]),
                                 ("PASS", "SYNTHETIC", "NOT_GRANTED"))
                self.assertEqual(result["payment"]["date"], case["notice"]["paid_date"])
                self.assertEqual(result["payment"]["reference"], case["notice"]["reference"])
                before = ledger.restore(result["before"], None)
                after = ledger.restore(result["after"], None)
                self.assertEqual((before.as_of, after.as_of), (self.demo["start"], self.demo["session"]))
                self.assertEqual((before.cash, len(before.rights)), (ledger.money("100"), 1))
                self.assertEqual((after.cash, after.rights), (ledger.money(final_cash), ()))
                self.assertEqual(ledger.measure(before, {}).rights, ledger.money(before_rights))
                self.assertEqual(ledger.measure(after, {}).nav, ledger.measure(before, {}).nav)
                self.assertEqual(after.paid_rights, ((case["right"]["security_id"], case["right"]["origin"]),))
                self.assertEqual((after.positions, after.queue, after.applied_orders), ((), (), ()))

    def test_zero_notice_missing_is_unknown_and_right_stays_open(self):
        case = self.cases["B"] | {"notice": None}
        provider = Mock(side_effect=run.control_provider)
        result = settlement.check(case, provider)
        provider.assert_called_once_with(case["right"], None, case["notice_sha256"])
        self.assertRefused(result, "UNKNOWN", "missing_notice")
        self.assertEqual((len(result["after"]["rights"]), result["after"]["rights"][0]["amount"]), (1, "0"))
        self.assertEqual(result["after"]["paid_rights"], ())

    def test_plan_cannot_manufacture_payment(self):
        case = self.cases["H"]
        positive = settlement.check(case, run.control_provider)
        provider = Mock(return_value=dict(scope="SYNTHETIC", authorization="NOT_GRANTED", status="PASS",
                                          reason="", payment=positive["payment"]))
        result = settlement.check(case | {"notice": None}, provider)
        self.assertRefused(result, "STOP", "payment_without_notice")

    def test_wrong_payment_key_keeps_original_state(self):
        case = self.cases["H"]
        for field, value in (("model", "B"), ("security_id", "TEST.RIGHT.M"), ("origin", "2020-02-21")):
            with self.subTest(field=field):
                result = settlement.check(case, run._other_payment(field, value))
                self.assertRefused(result, "STOP", "payment_key_mismatch")
                self.assertEqual(result["after"]["rights"][0]["security_id"], case["right"]["security_id"])

    def test_amount_mismatch_and_invalid_decimal(self):
        case = self.cases["H"]
        for amount in ("12.500001", "0", "25/2", "1.25e1", "+12.5", ""):
            with self.subTest(amount=amount):
                self.assertRefused(settlement.check(case, run._other_payment("amount_usd", amount)),
                                   "STOP", "payment_amount_mismatch")

    def test_equal_decimal_amount_with_trailing_zero(self):
        result = settlement.check(self.cases["H"], run._other_payment("amount_usd", "12.50"))
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["after"]["cash"], str(ledger.money("112.5")))

    def test_missing_or_untyped_amount_cannot_replace_zero(self):
        def without_amount(*args):
            result = run.control_provider(*args)
            del result["payment"]["amount_usd"]
            return result
        for provide in (without_amount, run._other_payment("amount_usd", 0), run._other_payment("amount_usd", False)):
            self.assertRefused(settlement.check(self.cases["B"], provide), "STOP", "invalid_payment_fields")

    def test_posted_date_and_reference_must_match_notice(self):
        case = self.cases["M"]
        for field, value, reason in (
                ("date", self.demo["session"], "payment_date_mismatch"),
                ("planned", self.demo["session"], "payment_date_mismatch"),
                ("reference", "TEST.REF.H", "payment_reference_mismatch")):
            with self.subTest(field=field):
                self.assertRefused(settlement.check(case, run._other_payment(field, value)), "STOP", reason)

    def test_duplicate_batch_rolls_back_first_payment_including_zero(self):
        for model, case in self.cases.items():
            with self.subTest(model=model):
                first = settlement.check(case, run.control_provider)
                repeated = run.repeated_payment(self.demo, first)
                self.assertRefused(repeated, "STOP", "invalid_or_repeated_payment")
                self.assertEqual(repeated["after"], first["before"])

    def test_already_posted_session_cannot_apply_again(self):
        posted = settlement.check(self.cases["H"], run.control_provider)
        after = ledger.restore(posted["after"], None)
        repeated = settlement._post(self.demo, after, (posted["payment"],))
        self.assertRefused(repeated, "STOP", "nonconsecutive_or_replayed_session")
        self.assertEqual(repeated["after"], posted["after"])

    def test_wrong_raw_and_recalculated_hash_refused_before_provider(self):
        case = self.cases["H"]
        bad_notice = case["notice"] | {"paid_date": self.demo["session"]}
        provider = Mock()
        tampered = case | {"notice": bad_notice}
        self.assertRefused(settlement.check(tampered, provider), "STOP", "notice_hash_mismatch")
        self.assertRefused(settlement.check(tampered | {"notice_sha256": settlement.digest(encode(bad_notice))}, provider),
                           "STOP", "notice_pin_mismatch")
        provider.assert_not_called()

    def test_only_exact_manifest_right_is_accepted(self):
        case = self.cases["B"]
        provider = Mock()
        for change in ({"scope": "MARKET"}, {"security_id": "TEST.RIGHT.OTHER"}, {"amount_usd": "1"}):
            result = settlement.check(case | {"right": case["right"] | change}, provider)
            self.assertRefused(result, "STOP", "right_outside_synthetic_manifest")
            self.assertIsNone(result["before"])
        provider.assert_not_called()

    def test_bad_scope_and_payment_on_refusal_are_refused(self):
        case = self.cases["M"]
        proven = run.control_provider(case["right"], encode(case["notice"]), case["notice_sha256"])
        bad = (proven | {"scope": "MARKET"}, proven | {"authorization": "GRANTED"}, proven | {"status": "UNKNOWN"})
        for value in bad:
            self.assertRefused(settlement.check(case, Mock(return_value=value)), "STOP", "invalid_provider_response")

    def test_provider_stop_remains_stop_without_posting(self):
        refuse = dict(scope="SYNTHETIC", authorization="NOT_GRANTED", status="STOP", reason="provider_conflict")
        result = settlement.check(self.cases["M"], Mock(return_value=refuse))
        self.assertRefused(result, "STOP", "provider_conflict")


if __name__ == "__main__":
    unittest.main()
