"""Проверки сохраненных продаж и изолированных пограничных случаев"""

import copy
import sys
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))
import archive_check as a


def fixture():
    order = {"model": "H", "signal": "2020-03-31", "execution": "2020-04-01", "security_id": "CUSIP.TEST",
             "held_at_signal": "10", "signed_order": "-10", "signal_mark_usd": "29.15", "order_limit_usd": "27.70"}
    mark = {"signal": "2020-03-31", "security_id": "CUSIP.TEST", "next_session": "2020-04-01",
            "source_next_session": "2020-04-01", "source_symbol": "TEST", "active": "0",
            "nominal_mark_admitted": "1", "admission": "CONDITIONAL", "mark_status": "conditional_nominal_close",
            "signal_at_utc": "2020-03-31T23:00:00+00:00", "mark_usd": "29.15"}
    close = {"signal": "2020-03-31", "date": "2020-04-01", "security_id": "CUSIP.TEST",
             "admissible": "OK", "source_status": "conditional_nominal_vendor_close", "unit": "USD",
             "cash_failure": "false", "basis_failure": "false", "share_factor_from_anchor": "1",
             "source_close_usd": "28.05", "admissible_close_usd": "28.05"}
    return order, mark, close


class SavedSalesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.calls = []

        def read(name):
            cls.calls.append(name)
            return (ROOT / name).read_bytes()

        original = a._compute

        def check_order(*args):
            if a.FILLS in cls.calls:
                raise AssertionError("reference read before calculation")
            return original(*args)

        with patch.object(a, "_compute", side_effect=check_order):
            cls.rows = a.build(read)

    def test_all_fourteen_orders_fully_fill_and_reference_matches(self):
        self.assertEqual(len(self.rows), 14)
        self.assertEqual(self.calls[-1], a.FILLS)
        self.assertTrue(all(row["order_status"] == "FULL" and row["reference_check"] == "PASS" and
                            row["scope"] == "TEST_ONLY" and row["authorization"] == "NOT_GRANTED" for row in self.rows))
        self.assertEqual(sum(row["position_effect"] == "FULL_POSITION_EXIT" for row in self.rows), 13)
        self.assertEqual(sum(row["position_effect"] == "PARTIAL_POSITION_SALE" for row in self.rows), 1)
        for row in self.rows:
            self.assertEqual(row["modeled_fill"], row["signed_order"])
            self.assertEqual(Fraction(row["modeled_commission_usd"]), abs(row["signed_order"]) * Fraction(row["close_usd"]) * Fraction(3, 10000))

    def test_partial_position_is_full_execution_of_a_four_share_order(self):
        partial, = [row for row in self.rows if row["position_effect"] == "PARTIAL_POSITION_SALE"]
        self.assertEqual((partial["model"], partial["security_id"], partial["held_at_signal"], partial["signed_order"],
                          partial["modeled_fill"], partial["modeled_residual_shares"]),
                         ("B", "CUSIP.760759100", 111, -4, -4, 107))

    def test_hash_mutation_and_wrong_reference_are_rejected(self):
        with self.assertRaisesRegex(a.Stop, "SHA mismatch"):
            a.build(lambda name: (ROOT / name).read_bytes() + (b" " if name == a.ORDERS else b""))
        row = copy.deepcopy(self.rows[0])
        ref = {field: str(row[field]) for field in a.TRADE}
        ref.update(archived_fill=str(row["modeled_fill"]), fill_price_usd=row["modeled_fill_price_usd"],
                   commission_usd=row["modeled_commission_usd"])
        for field, altered in (("archived_fill", "0"), ("fill_price_usd", "999"), ("commission_usd", "999")):
            with self.subTest(field=field), self.assertRaises(a.Stop):
                a._compare([copy.deepcopy(row)], [dict(ref, **{field: altered})])
        with self.assertRaisesRegex(a.Stop, "duplicate key"):
            a._compare([copy.deepcopy(row)], [ref, dict(ref)])
        with self.assertRaisesRegex(a.Stop, "key missing"):
            a._compare([copy.deepcopy(row)], [])


class SyntheticSaleTests(unittest.TestCase):
    def test_equal_limit_is_full_and_stress_neighbor_is_exact(self):
        order, mark, close = fixture()
        close.update(source_close_usd="27.70", admissible_close_usd="27.70")
        row = a._one(order, mark, close, "2020-04-01")
        self.assertEqual((row["order_status"], row["modeled_fill"], row["position_effect"]),
                         ("FULL", -10, "FULL_POSITION_EXIT"))
        self.assertEqual((row["last_full_bp"], row["first_not_full_bp"]), (0, 1))
        self.assertEqual(Fraction(row["modeled_commission_usd"]), Fraction("27.7") * 10 * Fraction(3, 10000))

    def test_below_limit_rejects_order_and_preserves_position(self):
        order, mark, close = fixture()
        close.update(source_close_usd="27.69", admissible_close_usd="27.69")
        row = a._one(order, mark, close, "2020-04-01")
        self.assertEqual((row["order_status"], row["modeled_fill"], row["modeled_residual_shares"], row["position_effect"]),
                         ("REJECT", 0, 10, "POSITION_UNCHANGED"))
        reference = {field: row[field] for field in a.TRADE}
        reference.update(archived_fill="0", fill_price_usd="", commission_usd="0")
        self.assertEqual(a._compare([row], [reference])[0]["reference_check"], "PASS")

    def test_unknown_mark_or_price_does_not_restore_saved_fill(self):
        order, mark, close = fixture()
        for mark_input, price_input in ((None, close), (mark, None),
                                        (dict(mark, nominal_mark_admitted="0", admission="UNKNOWN", mark_usd=""), close),
                                        (mark, dict(close, admissible="UNKNOWN", admissible_close_usd="", cash_failure="true"))):
            with self.subTest(mark=mark_input is None, price=price_input is None):
                row = a._one(order, mark_input, price_input, "2020-04-01")
                self.assertEqual((row["order_status"], row["modeled_fill"], row["modeled_residual_shares"], row["position_effect"]),
                                 ("UNKNOWN", "", "", "UNKNOWN"))
                reference = {field: row[field] for field in a.TRADE}
                reference.update(archived_fill="-10", fill_price_usd="28.05", commission_usd="1")
                self.assertEqual(a._compare([row], [reference])[0]["reference_check"], "NOT_COMPARABLE")

    def test_invalid_order_known_fields_and_known_source_contradictions_stop(self):
        order, mark, close = fixture()
        for changed in (dict(order, signed_order="-11"), dict(order, signed_order="0"),
                        dict(order, held_at_signal="garbage"), dict(order, order_limit_usd="27.71"),
                        dict(order, execution="2020-04-02")):
            with self.subTest(changed=changed), self.assertRaises(a.Stop):
                a._one(changed, mark, close, "2020-04-01")
        with self.assertRaises(a.Stop):
            a._one(order, None, dict(close, admissible_close_usd="-1"), "2020-04-01")
        with self.assertRaises(a.Stop):
            a._one(order, dict(mark, mark_usd="28"), None, "2020-04-01")
        with self.assertRaises(a.Stop):
            a._one(order, mark, dict(close, date="2020-04-02"), "2020-04-01")


if __name__ == "__main__":
    unittest.main(verbosity=2)
