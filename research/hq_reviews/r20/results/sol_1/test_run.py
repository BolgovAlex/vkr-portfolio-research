"""Синтетическая приемка командного интерфейса Sol 1"""

import csv
import io
import subprocess
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path


RUN = Path(__file__).with_name("run.py").resolve()
KEY_FIELDS = ("model", "signal", "security_id")
ORDER_FIELDS = KEY_FIELDS + (
    "control_raw_signed",
    "published_control_sent_signed",
    "published_control_limit_usd",
)
H_FIRST = ("H", "2019-12-31")
H_SECOND = ("H", "2020-01-31")
B_FIRST = ("B", "2019-12-31")
BUY = (*H_FIRST, "CUSIP.111111118")
SALE = (*H_FIRST, "CUSIP.222222226")
SECOND_BUY = (*H_FIRST, "CUSIP.333333334")
HOLD = (*H_FIRST, "CUSIP.444444442")


def balance(cash, packet=H_FIRST):
    return (*packet, "100000.00", cash)


class SubmissionContractTests(unittest.TestCase):
    def invoke(self, instruments, balances, targets):
        tables = (
            ("instruments.csv", KEY_FIELDS + ("held_shares", "mark_usd"), instruments),
            ("balances.csv", ("model", "signal", "nav_usd", "settled_usd"), balances),
            ("expected_targets.csv", KEY_FIELDS + ("rule_status", "target_shares"), targets),
        )
        with tempfile.TemporaryDirectory() as work:
            isolated = Path(work)
            input_path = isolated / "input"
            input_path.mkdir()
            for name, header, rows in tables:
                with (input_path / name).open("w", encoding="utf-8", newline="") as file:
                    writer = csv.writer(file)
                    writer.writerow(header)
                    writer.writerows(rows)

            output_path = isolated / "new_output"
            result = subprocess.run(
                [sys.executable, "-I", "-B", str(RUN), str(input_path), str(output_path)],
                cwd=isolated,
                capture_output=True,
                encoding="utf-8",
                check=False,
                timeout=20,
            )
            orders = output_path / "expected_orders.csv"
            return result, orders.read_text(encoding="utf-8") if orders.is_file() else None

    def assert_orders(self, instruments, balances, targets, expected):
        result, output = self.invoke(instruments, balances, targets)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIsNotNone(output, "expected_orders.csv")
        reader = csv.DictReader(io.StringIO(output))
        self.assertEqual(reader.fieldnames, list(ORDER_FIELDS))
        actual = {}
        for row in reader:
            key = tuple(row[field] for field in KEY_FIELDS)
            self.assertNotIn(key, actual)
            limit = row["published_control_limit_usd"]
            actual[key] = (
                Fraction(row["control_raw_signed"]),
                Fraction(row["published_control_sent_signed"]),
                Fraction(limit) if limit else None,
            )
        self.assertEqual(actual, expected)

    def assert_rejected(self, instruments, balances, targets, key, status="STOP"):
        result, output = self.invoke(instruments, balances, targets)
        diagnostic = result.stderr + result.stdout
        self.assertNotEqual(result.returncode, 0, diagnostic)
        self.assertIn(status, diagnostic)
        for part in key:
            self.assertIn(part, diagnostic)
        if output is not None:
            self.assertFalse(list(csv.DictReader(io.StringIO(output))), output)

    def test_exact_cash_wall_and_shortage_of_one_microdollar(self):
        instruments = [(*BUY, "0", "100")]
        targets = [(*BUY, "CELL", "2")]
        for cash, submitted in (
            ("210063/2000", 1),
            ("105.031499", 0),
            ("105.031499999999999999999999999999", 0),
        ):
            with self.subTest(cash=cash):
                limit = Fraction(105) if submitted else None
                self.assert_orders(instruments, [balance(cash)], targets, {BUY: (2, submitted, limit)})

    def test_directional_cent_limits_at_or_above_full_reserve(self):
        instruments = [(*BUY, "1", "1001/100"), (*SALE, "3", "20.01")]
        targets = [(*BUY, "CELL", "3"), (*SALE, "CELL", "1")]
        expected = {BUY: (2, 2, Fraction("10.51")), SALE: (-2, -2, Fraction("19.01"))}
        for cash in ("21.026306", "100.00"):
            with self.subTest(cash=cash):
                self.assert_orders(instruments, [balance(cash)], targets, expected)

    def test_zero_reserve_with_a_sale_and_a_hold(self):
        instruments = [(*SALE, "3", "20.01"), (*HOLD, "2", "1.03")]
        targets = [(*SALE, "CELL", "1"), (*HOLD, "HOLD", "2")]
        expected = {SALE: (-2, -2, Fraction("19.01")), HOLD: (0, 0, None)}
        self.assert_orders(instruments, [balance("0")], targets, expected)

    def test_zero_settled_cash_cannot_use_nav_or_finance_buys_with_a_sale(self):
        instruments = [(*BUY, "0", "10.01"), (*SALE, "3", "20.01")]
        targets = [(*BUY, "CELL", "2"), (*SALE, "CELL", "0")]
        expected = {BUY: (2, 0, None), SALE: (-3, -3, Fraction("19.01"))}
        self.assert_orders(instruments, [balance("0")], targets, expected)

    def test_buys_share_one_scale_per_book_and_signal(self):
        other_signal = (*H_SECOND, BUY[2])
        other_book = (*B_FIRST, BUY[2])
        instruments = [
            (*other_signal, "0", "10"),
            (*BUY, "0", "10"),
            (*SECOND_BUY, "0", "20"),
            (*other_book, "0", "10"),
        ]
        balances = [balance("100", H_SECOND), balance("0", B_FIRST), balance("36.761025")]
        targets = [
            (*BUY, "CELL", "3"),
            (*other_book, "CELL", "3"),
            (*SECOND_BUY, "CELL", "2"),
            (*other_signal, "CELL", "3"),
        ]
        expected = {
            BUY: (3, 1, Fraction("10.50")),
            SECOND_BUY: (2, 1, Fraction(21)),
            other_signal: (3, 3, Fraction("10.50")),
            other_book: (3, 0, None),
        }
        self.assert_orders(instruments, balances, targets, expected)

    def test_fractional_holding_is_rejected(self):
        self.assert_rejected(
            [(*BUY, "3/2", "100")], [balance("1000")], [(*BUY, "CELL", "2")], BUY
        )

    def test_unknown_target_is_rejected_even_with_zero_cash(self):
        for target in ("", "0"):
            with self.subTest(target=target):
                self.assert_rejected(
                    [(*BUY, "0", "100")], [balance("0")], [(*BUY, "UNKNOWN", target)], BUY, "UNKNOWN"
                )

    def test_conflicting_duplicates_are_rejected_in_each_table(self):
        instrument = (*BUY, "0", "100")
        target = (*BUY, "CELL", "2")
        cases = (
            ("instruments", [instrument, (*BUY, "1", "100")], [balance("1000")], [target], BUY),
            ("balances", [instrument], [balance("1000"), balance("100")], [target], H_FIRST),
            ("targets", [instrument], [balance("1000")], [target, (*BUY, "CELL", "3")], BUY),
        )
        for label, instruments, balances, targets, key in cases:
            with self.subTest(table=label):
                self.assert_rejected(instruments, balances, targets, key)

    def test_missing_and_orphan_issue_keys_are_rejected(self):
        instruments = [(*BUY, "0", "100"), (*SALE, "1", "100")]
        targets = [(*BUY, "CELL", "2"), (*SALE, "CELL", "0")]
        with self.subTest(table="expected_targets.csv"):
            self.assert_rejected(instruments, [balance("1000")], targets[:1], SALE)
        with self.subTest(table="instruments.csv"):
            self.assert_rejected(instruments[:1], [balance("1000")], targets, SALE)

    def test_missing_and_orphan_balance_keys_are_rejected(self):
        other_book = (*B_FIRST, BUY[2])
        instruments = [(*BUY, "0", "100"), (*other_book, "0", "100")]
        targets = [(*BUY, "CELL", "2"), (*other_book, "CELL", "2")]
        with self.subTest(balance="missing"):
            self.assert_rejected(instruments, [balance("1000")], targets, B_FIRST)
        with self.subTest(balance="orphan"):
            self.assert_rejected(
                instruments[:1], [balance("1000"), balance("1000", B_FIRST)], targets[:1], B_FIRST
            )

    def test_replacing_one_valid_target_changes_only_its_order(self):
        instruments = [(*BUY, "1", "10"), (*HOLD, "2", "20")]
        balances = [balance("100")]
        for target, quantity in (("3", 2), ("5", 4)):
            with self.subTest(target=target):
                self.assert_orders(
                    instruments,
                    balances,
                    [(*BUY, "CELL", target), (*HOLD, "HOLD", "2")],
                    {BUY: (quantity, quantity, Fraction("10.50")), HOLD: (0, 0, None)},
                )


if __name__ == "__main__":
    unittest.main()
