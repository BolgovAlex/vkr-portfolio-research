from datetime import date
from fractions import Fraction
import importlib.util
from pathlib import Path
import unittest

from api import claims
from run import UNOCAL, claim_row, disk, fractional_component, timeline_row, unique_terms


def terms(**overrides):
    fields = {
        "event_id": "TERMS|TEST|2005-08-10|CONVERSION", "series": "TERMS", "issue": "TEST",
        "effective": "2005-08-10", "kind": "CONVERSION", "branch": "ordinary", "source_line": "2",
        "signal": "2005-07-29", "gap": "", "cash": "4.125", "successor": "ABC", "ratio": "0.5009",
        "special": "", "record": "", "announced_payment": "", "note": "",
    }
    return {**fields, **overrides}


def two_boundaries(**overrides):
    return {"cash": "", "special": "7.50", "record": "2007-03-21", **overrides}


class ClaimsTests(unittest.TestCase):
    def test_conditional_amount_preserves_subcent_precision(self):
        amount = claims({"cash": "29.755634", "special": ""}, 3, None)
        self.assertEqual(amount, {"exchange_cash": Fraction(44_633_451, 500_000), "special_cash": None, "free_delta": 0})

    def test_zero_on_exchange_boundary_retains_dividend(self):
        self.assertEqual(claims(two_boundaries(), 0, 1),
                         {"exchange_cash": 0, "special_cash": Fraction(15, 2), "free_delta": 0})

    def test_zero_on_record_boundary_leaves_other_leg_unknown(self):
        self.assertEqual(claims(two_boundaries(), 1, 0),
                         {"exchange_cash": None, "special_cash": 0, "free_delta": 0})

    def test_unknown_quantities_do_not_turn_into_zero(self):
        self.assertEqual(claims(two_boundaries(), None, None),
                         {"exchange_cash": None, "special_cash": None, "free_delta": 0})
        self.assertIsNone(claims({"cash": "2", "special": ""}, None, 0)["exchange_cash"])
        self.assertIsNone(claims({"cash": "2", "special": ""}, 0, 0)["special_cash"])

    def test_explicit_zero_rate_is_independent_of_missing_quantity(self):
        self.assertEqual(claims(two_boundaries(cash="0", special="0"), None, None),
                         {"exchange_cash": 0, "special_cash": 0, "free_delta": 0})

    def test_record_date_can_be_known_with_rate_missing(self):
        row = two_boundaries(special="")
        self.assertIsNone(claims(row, 1, 1)["special_cash"])
        self.assertEqual(claims(row, 1, 0)["special_cash"], 0)

    def test_deadlines_and_hypothetical_receipts_do_not_create_a_credit(self):
        class TermsOnly(dict):
            def get(self, field, default=None):
                if field in {"announced_payment", "actual_credit_date", "available_cash"}:
                    raise AssertionError(f"прочли поле вне условных прав {field}")
                return super().get(field, default)

        row = two_boundaries(announced_payment="2007-04-04", actual_credit_date="2007-04-05", available_cash="100")
        self.assertEqual(claims(TermsOnly(row), 1, 1), claims(two_boundaries(), 1, 1))
        self.assertEqual(claims(row, 1, 1)["free_delta"], 0)

    def test_invalid_type_negative_value_or_absent_column_stops(self):
        for quantity in (-1, True, 1.0, Fraction(1), "1"):
            with self.subTest(quantity=quantity), self.assertRaises(ValueError):
                claims(two_boundaries(), quantity, 1)
            with self.subTest(record_quantity=quantity), self.assertRaises(ValueError):
                claims(two_boundaries(), 1, quantity)
        for row in (two_boundaries(special="-0.01"), two_boundaries(special="inf"), two_boundaries(cash="1/0"),
                    two_boundaries(cash=0), two_boundaries(record="2007-02-29"), {"special": ""}):
            with self.subTest(row=row), self.assertRaises(ValueError):
                claims(row, 1, 1)

    def test_full_path_import(self):
        source = Path(__file__).with_name("api.py").resolve()
        spec = importlib.util.spec_from_file_location("r115_sol3_test", source)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module.claims(two_boundaries(), 1, 1)["special_cash"], Fraction(15, 2))


class LedgerDiagnosticsTests(unittest.TestCase):
    def test_duplicate_or_conflicting_branch_does_not_create_new_claim(self):
        original = terms()
        for other in (original, {**original, "cash": "4.00"}):
            with self.subTest(other=other), self.assertRaisesRegex(ValueError, "повтор или конфликт ветви"):
                list(unique_terms([original, other]))

    def test_alternatives_share_one_component_key(self):
        first = terms()
        second = terms(branch="stock_election", cash="0")
        alternatives = [claim_row(row, ratio, unit) for row, ratio, unit in unique_terms([first, second])]
        self.assertNotEqual(alternatives[0]["exchange_cash_per_old_usd"], alternatives[1]["exchange_cash_per_old_usd"])
        self.assertEqual(alternatives[0]["exchange_claim_key"], alternatives[1]["exchange_claim_key"])
        self.assertTrue(all(row["free_delta_usd"] == 0 for row in alternatives))

    def test_absence_of_special_event_is_separate_from_missing_record_quantity(self):
        plain = terms()
        dated = terms(special="7.50", record="2005-08-09")
        plain_claim = claim_row(plain, Fraction("0.5009"), claims(plain, 1, 1))
        dated_claim = claim_row(dated, Fraction("0.5009"), claims(dated, 1, 1))
        self.assertEqual(plain_claim["special_account_status"], "NO_SEPARATE_EVENT_IN_TERMS")
        self.assertEqual(dated_claim["special_account_status"], "RECORD_QUANTITY_UNKNOWN")
        self.assertIsNone(dated_claim["special_cash_with_unknown_record_quantity_usd"])
        self.assertEqual(disk(dated_claim)["special_cash_with_unknown_record_quantity_usd"], "UNKNOWN")

    def test_fraction_promise_keeps_amount_open(self):
        row = terms(event_id=UNOCAL, note="Fractional share receives cash when applicable.")
        fractional, cash, status = fractional_component(row, Fraction("1.03"))
        self.assertEqual(fractional, Fraction(3, 100))
        self.assertIsNone(cash)
        self.assertEqual(status, "CASH_PROMISED_AMOUNT_UNKNOWN")

    def test_calendar_payment_lag_is_not_credit_and_same_day_order_stays_open(self):
        row = terms(signal="2005-08-10", announced_payment="2005-08-17")
        timeline = timeline_row(row)
        self.assertEqual(timeline["announced_payment"], date(2005, 8, 17))
        self.assertEqual(timeline["effective_to_announced_payment_days"], 7)
        for field in ("same_day_order_status", "actual_credit_status", "cash_availability_status"):
            self.assertEqual(timeline[field], "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
