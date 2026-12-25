"""Авторские проверки без движения трех закрепленных счетов."""

from dataclasses import replace
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger
from research.hq_reviews.r34.results.sol_2 import exposure, fe, inputs, run


class ExposureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        inputs.verify()
        from research.hq_reviews.r34.march import sources

        date = exposure.DAY
        cls.raw, = [raw for current, raw in sources() if current == date]
        cls.pin = inputs.one(inputs.rows(inputs.R34 / "march.csv"), signal=inputs.SIGNAL, date=date)["source_sha256"]

    def assess(self, model, sold, provider=None):
        provider = run.control_provider(self.pin) if provider is None else provider
        return exposure.assess(model, sold, self.raw, self.pin, provider)

    def test_all_integer_reductions_and_bounds(self):
        caps = {"H": 17, "B": 29, "M": 17}
        for model, initial in caps.items():
            for sold in range(initial + 1):
                with self.subTest(model=model, sold=sold):
                    row = self.assess(model, sold)
                    remaining = initial - sold
                    self.assertEqual(row["initial_shares"], initial)
                    self.assertEqual(row["remaining_shares"], remaining)
                    self.assertEqual((row["price_coefficient"], row["rate_coefficient"]), (remaining, remaining))
                    expected = "ZERO_COEFFICIENT" if remaining == 0 else "UNKNOWN"
                    self.assertEqual((row["price_dependency"], row["new_right_dependency"]), (expected, expected))
                    self.assertEqual(row["dte_valuation"], "INDEPENDENT_AT_ZERO" if remaining == 0 else "UNKNOWN")
                    self.assertEqual((row["price_admissible"], row["event_source_status"],
                                      row["rate_availability"], row["provider_status"]),
                                     ("UNKNOWN", "STOP", "UNKNOWN", "PASS"))
                    self.assertEqual((row["live_status"], row["last_close"], row["account_advanced"]),
                                     ("STOP", inputs.SIGNAL, 0))

    def test_one_share_left(self):
        row = self.assess("H", 16)
        self.assertEqual((row["price_coefficient"], row["rate_coefficient"], row["dte_valuation"]),
                         (1, 1, "UNKNOWN"))

    def test_unknown_sale_never_implies_zero(self):
        for model in inputs.MODELS:
            row = self.assess(model, None)
            self.assertEqual((row["sold_shares"], row["remaining_shares"], row["price_coefficient"],
                              row["rate_coefficient"], row["dte_valuation"]), ("UNKNOWN",) * 5)

    def test_oversale_and_noninteger_refused_before_provider(self):
        provider = Mock()
        for bad in (18, 30, -1, True, 0.0, "0"):
            with self.subTest(sold=bad):
                with self.assertRaisesRegex(ValueError, "invalid_sale_quantity"):
                    self.assess("H", bad, provider)
        provider.assert_not_called()

    def test_missing_source_preserves_unknown_and_stop(self):
        provider = Mock()
        row = exposure.assess("H", 16, None, self.pin, provider)
        self.assertEqual((row["provider_status"], row["provider_reason"]), ("UNKNOWN", "missing_source_document"))
        self.assertEqual((row["price_admissible"], row["event_source_status"], row["live_status"]),
                         ("UNKNOWN", "STOP", "STOP"))
        self.assertEqual(row["remaining_shares"], 1)
        provider.assert_not_called()

    def test_tampering_and_unpinned_digest_refused(self):
        provider = Mock()
        for raw, pin in ((self.raw + b" ", self.pin), (self.raw + b" ", inputs.digest(self.raw + b" ")),
                         (self.raw, "0" * 64)):
            with self.subTest(pin=pin):
                row = exposure.assess("H", 17, raw, pin, provider)
                self.assertEqual((row["provider_status"], row["provider_reason"], row["live_status"]),
                                 ("STOP", "source_day_pin_mismatch", "STOP"))
        provider.assert_not_called()

    def test_provider_gets_only_selected_day_and_full_nominal_slot(self):
        provider = Mock(side_effect=run.control_provider(self.pin))
        row = self.assess("B", 29, provider)
        slot = inputs.one(inputs.rows(inputs.HQ / "r29/inputs/slots.csv"), slot="8")
        provider.assert_called_once_with(slot, exposure.DAY, self.raw, self.pin)
        self.assertEqual(row["provider_status"], "PASS")

    def test_missing_block_even_at_full_exit(self):
        def omit_block(*args):
            return run.control_provider(self.pin)(*args) | {"blocked": []}

        row = self.assess("M", 17, omit_block)
        self.assertEqual((row["remaining_shares"], row["event_source_status"], row["provider_status"],
                          row["provider_reason"], row["live_status"]),
                         (0, "STOP", "STOP", "provider_blocked_keys_mismatch", "STOP"))

    def test_injected_terms_refused_despite_correct_block(self):
        def inject(*args):
            return run.control_provider(self.pin)(*args) | {"terms": b"{}"}

        row = self.assess("B", 29, inject)
        self.assertEqual((row["provider_status"], row["provider_reason"]), ("STOP", "provider_terms_mismatch"))
        self.assertEqual((row["rate_availability"], row["rate_coefficient"]), ("UNKNOWN", 0))

    def test_provider_refusal_is_separate_from_source_status(self):
        provider = Mock(side_effect=ValueError("test"))
        row = self.assess("H", 17, provider)
        self.assertEqual((row["provider_status"], row["provider_reason"], row["event_source_status"]),
                         ("STOP", "provider_refused", "STOP"))

    def test_old_dte_right_survives_zero_stock_and_new_coefficients(self):
        old = ledger.Right(exposure.DTE, "2020-02-20", "2020-03-20", ledger.money("1.25"))
        independent = ledger.State("H", inputs.SIGNAL, ledger.AFTER, ledger.money("10"), (), rights=(old,))
        before = ledger.snapshot(independent)
        row = self.assess("H", 17)
        self.assertEqual((row["price_coefficient"], row["rate_coefficient"]), (0, 0))
        self.assertEqual(ledger.measure(independent, {}).rights, old.amount)
        self.assertEqual(ledger.measure(independent, {}).nav, ledger.money("11.25"))
        self.assertEqual(ledger.snapshot(independent), before)


class FeTests(unittest.TestCase):
    calendar = ledger.Calendar((inputs.SIGNAL, fe.NEXT), {})
    day = ledger.Session(fe.NEXT, (), (), {}, True)

    def fixture(self, amount):
        right = ledger.Right("TEST_FE", "2020-02-06", "2020-03-01", ledger.money(amount))
        return ledger.State("H", inputs.SIGNAL, ledger.AFTER, ledger.money("10"), (), rights=(right,)), right

    def payment(self, state, right):
        return ledger.Event(state.model, right.planned, right.security_id, ledger.PAYMENT, right.origin, right.amount)

    def test_due_payment_missing_on_weekend_including_zero(self):
        for amount in ("2.25", "0"):
            with self.subTest(amount=amount):
                state, right = self.fixture(amount)
                before = ledger.snapshot(state)
                with self.assertRaises(ledger.LedgerError) as caught:
                    ledger.advance(state, self.calendar, self.day)
                issue = caught.exception.issue
                self.assertEqual((issue["action"], issue["status"], issue["reason"], issue["security_id"]),
                                 ("dividend_payment", "UNKNOWN", "unproved_due_payment", right.security_id))
                self.assertEqual(ledger.snapshot(state), before)

    def test_no_automatic_roll_to_next_session(self):
        state, right = self.fixture("2.25")
        payment = replace(self.payment(state, right), date=fe.NEXT)
        before = ledger.snapshot(state)
        with self.assertRaisesRegex(ledger.LedgerError, "payment_outside_opening_interval"):
            ledger.advance(state, self.calendar, replace(self.day, off_session_payments=(payment,)))
        with self.assertRaisesRegex(ledger.LedgerError, "unproved_due_payment"):
            ledger.advance(state, self.calendar, replace(self.day, events=(payment,)))
        self.assertEqual(ledger.snapshot(state), before)

    def test_synthetic_receipt_requires_same_key_date_and_amount(self):
        state, right = self.fixture("2.25")
        receipt = self.payment(state, right)
        opened, paid = {right.key: right}, set()
        for invalid, reason in (
                (replace(receipt, model="M"), "invalid_or_repeated_payment"),
                (replace(receipt, date=fe.NEXT), "payment_date_or_amount"),
                (replace(receipt, amount=ledger.money("2.24")), "payment_date_or_amount"),
                (replace(receipt, origin="2020-02-05"), "payment_without_open_right")):
            with self.subTest(reason=reason):
                with self.assertRaisesRegex(ledger.LedgerError, reason):
                    ledger.pay(invalid, opened, paid, state.model)
                self.assertEqual((opened, paid), ({right.key: right}, set()))
        self.assertEqual(ledger.pay(receipt, opened, paid, state.model), right.amount)
        self.assertEqual((opened, paid), ({}, {right.key}))
        with self.assertRaisesRegex(ledger.LedgerError, "invalid_or_repeated_payment"):
            ledger.pay(receipt, opened, paid, state.model)

    def test_pinned_fe_receipts_remain_open(self):
        books, result = run.check_books()
        self.assertEqual([row["slot"] for row in books], ["7", "8", "9"])
        self.assertEqual([row["right_usd"] for row in result], ["68.25", "0", "64.35"])
        for row in result:
            self.assertEqual((row["last_close"], row["planned_date"], row["planned_session"]),
                             (inputs.SIGNAL, "2020-03-01", 0))
            self.assertEqual((row["queue_right_status"], row["evidence_status"], row["account_advanced"]),
                             ("OPEN", "MISSING", 0))
            self.assertEqual((row["ledger_status"], row["ledger_reason"], row["terra_b_status"], row["terra_b_reason"]),
                             ("UNKNOWN", "unproved_due_payment", "STOP", "overdue_open_right"))


if __name__ == "__main__":
    unittest.main()
