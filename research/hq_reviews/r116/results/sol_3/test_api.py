from fractions import Fraction
from unittest import TestCase

from api import AFTER_WINDOW, UNRESOLVED, economic_events, entitlement


def dividend(**changes):
    return {
        "signal": "2021-10-29",
        "issue": "1",
        "date": "2021-12-01",
        "entry": "0",
        "kind": "dividends",
        "status": "cash_amount_and_payable_supported",
        "factor": "1",
        "basis_failure": "0",
        "cash_failure": "0",
        "cash": "0.375",
        "due": "2021-12-15",
        "fix": "",
        "fix_due": "",
    } | changes


def new_path(**changes):
    return dividend(signal="2021-11-30", entry="1") | changes


def split(**changes):
    return dividend(kind="splits", status="quantity_split_with_document",
                    factor="2", cash="", due="") | changes


class EntitlementTests(TestCase):
    def test_entitlement_is_once_on_shared_close_and_uses_old_shares(self):
        rows = [new_path(cash="0.3750", factor="1.00"), dividend()]
        self.assertEqual(entitlement(rows, 10), {
            "rate": Fraction(3, 8),
            "due": "2021-12-15",
            "old_right": Fraction(15, 4),
            "new_right": 0,
            "free_delta": 0,
        })
        self.assertEqual(entitlement(rows[::-1], 10), entitlement(rows, 10))
        self.assertEqual(entitlement(rows, 0)["old_right"], 0)

    def test_no_atomic_adjustment_between_two_signals(self):
        rows = [dividend(), new_path()]
        result = entitlement(rows, None)
        self.assertEqual(result["rate"], Fraction(3, 8))
        self.assertEqual(result["due"], "2021-12-15")
        self.assertIsNone(result["old_right"])
        self.assertEqual(result["new_right"], 0)
        self.assertEqual(result["free_delta"], 0)

    def test_exact_fractional_quantity(self):
        self.assertEqual(entitlement([dividend()], Fraction(3, 2))["old_right"],
                         Fraction(9, 16))

    def test_documented_fix_does_not_remove_original_failure(self):
        row = dividend(status=UNRESOLVED, cash_failure="1", cash="", due="",
                       fix="0.43", fix_due="2021-12-29")
        event, = economic_events([row])
        self.assertIsNone(event.rate_before)
        self.assertIsNone(event.due_before)
        self.assertTrue(event.cash_failure)
        result = entitlement([row], 10)
        self.assertEqual(result["old_right"], Fraction(43, 10))
        self.assertEqual(result["due"], "2021-12-29")
        self.assertEqual(result["free_delta"], 0)
        self.assertEqual(row["cash"], "")

    def test_legacy_zero_does_not_supply_rate(self):
        rows = [dividend(status=UNRESOLVED, cash="0.00", due="", cash_failure="1")]
        result = entitlement(rows, 10)
        self.assertIsNone(result["rate"])
        self.assertIsNone(result["old_right"])
        self.assertEqual(result["new_right"], 0)
        self.assertEqual(result["free_delta"], 0)
        self.assertEqual(entitlement(rows, 0)["old_right"], 0)

    def test_known_rate_and_known_due_are_independent(self):
        for cash, due, old_right in (
            ("0.375", "", Fraction(15, 4)),
            ("", "2021-12-15", None),
        ):
            with self.subTest(cash=cash, due=due):
                row = dividend(cash=cash, due=due, cash_failure="1", status=UNRESOLVED)
                result = entitlement([row], 10)
                self.assertEqual(result["rate"], Fraction(cash) if cash else None)
                self.assertEqual(result["due"], due or None)
                self.assertEqual(result["old_right"], old_right)

    def test_after_window_remains_a_term_without_credit(self):
        rows = [dividend(due=AFTER_WINDOW, status="payment_outside_development",
                         cash_failure="1")]
        result = entitlement(rows, 2)
        self.assertEqual(result["due"], AFTER_WINDOW)
        self.assertEqual(result["old_right"], Fraction(3, 4))
        self.assertEqual(result["free_delta"], 0)

    def test_split_and_distribution_do_not_create_cash_right(self):
        for row in (split(), split(status="primary_distribution_outside_simple_cash_ledger",
                                   basis_failure="1", factor="1")):
            with self.subTest(status=row["status"]):
                self.assertEqual(entitlement([row], 10), {
                    "rate": None, "due": None, "old_right": None, "new_right": None,
                    "free_delta": 0,
                })
                self.assertEqual(economic_events([row])[0].status, row["status"])

    def test_unresolved_basis_preserves_documented_rate_but_blocks_old_right(self):
        rows = [dividend(), split(basis_failure="1", factor="1",
                                 status="unresolved_basis_distribution_or_multiple_actions")]
        self.assertEqual(len(economic_events(rows)), 2)
        result = entitlement(rows, 5)
        self.assertEqual(result["rate"], Fraction(3, 8))
        self.assertIsNone(result["old_right"])
        self.assertEqual(result["new_right"], 0)

    def test_differing_unit_amount_or_due_blocks_coalescence(self):
        for field, value, reason in (
            ("factor", "2", "INCONSISTENT_FACTOR"),
            ("cash", "0.376", "INCONSISTENT_RATE"),
            ("due", "2021-12-14", "INCONSISTENT_DUE"),
        ):
            with self.subTest(field=field):
                with self.assertRaisesRegex(ValueError, reason):
                    entitlement([dividend(), new_path(**{field: value})], 1)

    def test_duplicate_path_and_wrong_entry_order_are_not_neighbors(self):
        for rows in ([dividend(), dividend()], [dividend(), new_path(entry="0")]):
            with self.subTest(rows=rows):
                with self.assertRaisesRegex(ValueError, "INVALID_NEIGHBOR_PATHS"):
                    economic_events(rows)

    def test_bad_key_or_structure(self):
        for rows, reason in (
            ([], "NONEMPTY_LIST"),
            ([dividend(cash=None)], "INVALID_EVENT_FIELDS"),
            ([dividend(issue="-1")], "INVALID_ISSUE"),
            ([dividend(signal="2021-12-02")], "SIGNAL_AFTER_EVENT"),
            ([dividend(), new_path(issue="2")], "DIFFERENT_ISSUE_OR_SESSION"),
            ([dividend(), new_path(date="2021-12-02")], "DIFFERENT_ISSUE_OR_SESSION"),
            ([dividend(due="2021-11-30")], "DUE_BEFORE_EVENT"),
            ([dividend(fix="1")], "CORRECTION_REPLACES_KNOWN_FACT"),
        ):
            with self.subTest(reason=reason):
                with self.assertRaisesRegex(ValueError, reason):
                    entitlement(rows, 1)

    def test_wrong_quantity_is_rejected(self):
        for quantity in (-1, True, 1.0, "1"):
            with self.subTest(quantity=quantity):
                with self.assertRaisesRegex(ValueError, "INVALID_PRIOR_QUANTITY"):
                    entitlement([dividend()], quantity)
