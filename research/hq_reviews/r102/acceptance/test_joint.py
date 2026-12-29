import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint


class Boundaries(unittest.TestCase):
    def test_same_month_wrong_day(self):
        with self.assertRaisesRegex(ValueError, "keys"):
            joint.take(iter([("2020-01-30", {("A",): 1})]), "2020-01-31", {("A",)})

    def test_duplicate(self):
        with self.assertRaises(ValueError):
            joint.index([{"key": "A"}, {"key": "A"}], "key")

    def test_prior_cash(self):
        actual = joint.read

        def damaged(path):
            for row in actual(path):
                if path.name == "ledger.csv" and row["month"] == "2021-01":
                    row["opening_cash_micro"] = str(
                        int(row["opening_cash_micro"]) - 8_000_000
                    )
                yield row

        axis = list(actual(joint.A / "months.csv"))
        with (
            patch.object(joint, "read", damaged),
            self.assertRaisesRegex(ValueError, "opening_cash_micro"),
        ):
            joint.lesson(axis)

    def test_delayed_payment(self):
        actual = joint.read

        def damaged(path):
            for row in actual(path):
                if (
                    path.name == "example.csv"
                    and row["scenario"] == "DELAY_B"
                    and row["as_of"] == "2021-01-05"
                ):
                    row["available_micro"] = "422880000"
                yield row

        axis = list(actual(joint.A / "months.csv"))
        with (
            patch.object(joint, "read", damaged),
            self.assertRaisesRegex(ValueError, "available_micro"),
        ):
            joint.lesson(axis)
