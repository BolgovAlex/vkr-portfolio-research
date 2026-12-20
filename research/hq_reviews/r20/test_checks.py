"""Проверки после чтения входов, независимо от барьера SHA-256"""
import runpy
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

hq = runpy.run_path(str(Path(__file__).with_name("check.py")))


class Probes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        groups, _ = hq["orders"]()
        cls.states, cls.released = hq["packets"](groups)

    def rejected(self, stem, column, value, policy=None, task="cash_test"):
        fn = hq[task]
        original = hq["read"]

        def change(src, name):
            rows = original(src, name)
            if name == stem:
                row = next(r for r in rows if not policy or r.get("policy") == policy)
                self.assertNotEqual(row[column], value)
                row[column] = value
            return rows

        with patch.dict(fn.__globals__, read=change):
            with self.assertRaises(ValueError):
                if task == "cash_test":
                    fn(self.released, self.states)
                else:
                    fn()

    def test_nonbinding_book(self):
        self.rejected("shared_witness_books", "shared_vector_reserve_usd", "9694.882071", "H")

    def test_changed_event(self):
        self.rejected("shared_witness_books", "same_shared_vector", "{}","M")

    def test_shifted_initial_cash(self):
        self.rejected("cash_variants", "initial_cash_after_reserve_usd", "0")

    def test_false_match(self):
        self.rejected("output/stopped_identity", "status", "PASS", task="control")

    def test_missing_book_is_not_zero(self):
        self.rejected("paths", "loss_usd", "0", "M", "risk")

    def test_larger_order(self):
        self.rejected("output/lots", "published_control_sent_signed", "999999", task="orders")

    def test_open_bound(self):
        self.assertTrue(hq["inside"]("[1/2,1)", Fraction(1,2)))
        self.assertFalse(hq["inside"]("[1/2,1)", Fraction(1)))


if __name__ == "__main__":
    unittest.main()
