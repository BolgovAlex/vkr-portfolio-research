from fractions import Fraction
from unittest import TestCase

from api import accrual


def earned(**changes):
    return {
        "model": "B", "issue": "1", "date": "2020-06-12", "origin": "2020-06-12",
        "planned": "2020-07-07", "kind": "earned", "prior": "138", "amount_micro": "84180000",
    } | changes


def session(**changes):
    return {
        "issue": "1", "date": "2020-06-12", "paths": "1", "rate": "61/100",
        "due": "2020-07-07", "split": "1", "after": "4", "first_unknown": "",
    } | changes


class AccrualTests(TestCase):
    def test_exact_accrual_uses_prior_and_never_rescales_it_by_after(self):
        amount = Fraction(4209, 50)
        self.assertEqual(accrual(earned(current="0"), session()), {
            "observed": amount, "implied": amount, "delta": 0, "status": "MATCH",
        })

    def test_delta_is_implied_minus_observed(self):
        result = accrual(earned(), session(rate="0.62"))
        self.assertEqual(result["delta"], Fraction(69, 50))
        self.assertEqual(result["status"], "DIFF")

    def test_unknown_rate_preserves_positive_observed_right(self):
        for rate in ("", "UNKNOWN"):
            with self.subTest(rate=rate):
                self.assertEqual(accrual(earned(), session(rate=rate)), {
                    "observed": Fraction(4209, 50), "implied": None,
                    "delta": None, "status": "UNKNOWN",
                })

    def test_only_explicit_prior_zero_proves_zero(self):
        zero = accrual(earned(prior="0", amount_micro="0"), session(rate="UNKNOWN"))
        self.assertEqual(zero, dict(observed=0, implied=0, delta=0, status="ZERO_QUANTITY"))
        missing = accrual(earned(prior="", amount_micro="0"), session(rate="UNKNOWN"))
        self.assertEqual(missing, dict(observed=0, implied=None, delta=None, status="UNKNOWN"))

    def test_unknown_observed_amount_keeps_documented_implied_amount(self):
        result = accrual(earned(amount_micro=""), session())
        self.assertEqual(result, dict(observed=None, implied=Fraction(4209, 50),
                                      delta=None, status="UNKNOWN"))

    def test_outside_and_unresolved_unit_block_positive_implied_amount(self):
        for patch in ({"paths": "0"}, {"split": "2"}, {"split": "UNKNOWN"},
                      {"first_unknown": "2020-06-10"}, {"first_unknown": "2020-06-12"},
                      {"first_unknown": "UNKNOWN"}):
            with self.subTest(patch=patch):
                self.assertIsNone(accrual(earned(), session(**patch))["implied"])
        self.assertEqual(accrual(earned(), session(first_unknown="2020-06-15"))["delta"], 0)

    def test_mixed_issue_dates_and_payment_inputs_are_rejected(self):
        for entry, mark in (
            (earned(), session(issue="2")), (earned(), session(date="2020-06-13")),
            (earned(kind="paid"), session()), (earned(date="2020-07-07"), session()),
        ):
            with self.subTest(entry=entry, mark=mark):
                with self.assertRaisesRegex(ValueError, "WRONG_ACCRUAL_KEY"):
                    accrual(entry, mark)

    def test_bad_field_shape_negative_quantity_and_bad_fraction_are_rejected(self):
        for entry, mark, reason in (
            (earned(prior=None), session(), "INVALID_CSV_ROW"),
            (earned(prior="-2"), session(), "INVALID_NONNEGATIVE_INTEGER"),
            (earned(), session(rate="3/0"), "INVALID_RATE"),
            (earned(), session(paths="3"), "INVALID_SESSION_UNIT"),
            (earned(), session(split="0"), "INVALID_SESSION_UNIT"),
        ):
            with self.subTest(reason=reason):
                with self.assertRaisesRegex(ValueError, reason):
                    accrual(entry, mark)
