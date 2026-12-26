"""Авторские проверки предварительной сверки и отказа до выдачи результатов."""

from copy import deepcopy
from decimal import Decimal
from fractions import Fraction
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import sys


ROOT = Path(__file__).resolve().parents[5]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from research.hq_reviews.r43.results.sol_2 import run as sol2


class PreflightTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tables = sol2._tables(ROOT)
        books = {row["model"]: row for row in tables[sol2.BOUNDARY]}
        cls.funds = [{name: row[name] for name in sol2.FUNDS_FIELDS} for row in books.values()]
        cls.rights = [{
            **{name: books[row["model"]][name] for name in sol2.K},
            **{name: row[name] for name in (*sol2.RIGHT_KEY, "amount_usd", "action")},
            "actual_credit": "UNKNOWN",
            "actual_available": "UNKNOWN",
        } for row in tables[sol2.QUEUE]]
        cls.prices = [{
            **{name: books[row["model"]][name] for name in sol2.K},
            **{name: row[name] for name in (
                "security_id", "trade_side", "quantity", "mark_usd", "limit_usd",
            )},
            "actual_depth": row["actual_depth"],
            "actual_execution": row["execution"],
        } for row in tables[sol2.WITNESSES] if (row["side"], row["witness"]) == ("ALL", "guarantee")]

    def setUp(self):
        self.packet = deepcopy((self.funds, self.rights, self.prices))

    def assert_rejected(self, reason):
        before = deepcopy(self.packet)
        with patch.object(sol2, "_summaries", side_effect=AssertionError("partial result")) as summary:
            with self.assertRaisesRegex(ValueError, reason):
                sol2.preflight(ROOT, *self.packet)
            summary.assert_not_called()
        self.assertEqual(self.packet, before)

    def test_complete_packet_and_exact_reserves(self):
        self.assertEqual(tuple(map(len, self.packet)), (3, 18, 41))
        results = sol2.preflight(ROOT, *self.packet)
        self.assertEqual(self.packet, (self.funds, self.rights, self.prices))
        expected = {
            "H": ("20", "13", "40147.790725", "437.621622"),
            "B": ("19", "14", "53560.833431", "414.642587"),
            "M": ("20", "14", "40154.312681", "386.151924"),
        }
        self.assertEqual({row["model"] for row in results}, expected.keys())
        self.assertEqual(len(results), 3)
        for row in results:
            model = row["model"]
            self.assertEqual(
                tuple(row[name] for name in ("rows", "nonzero", "reserve_usd", "unused_usd")),
                expected[model],
            )
            self.assertEqual(tuple(row[name] for name in ("open_rights", "blocking_rights")), ("6", "1"))
            self.assertEqual(
                tuple(row[name] for name in ("transition", "submission", "price_reads")),
                ("STOP", "STOP", "0"),
            )
            independent_reserve = sum(
                Decimal(p["quantity"]) * Decimal(p["limit_usd"]) * Decimal("1.0003")
                for p in self.prices if p["model"] == model and p["trade_side"] == "BUY"
            )
            self.assertEqual(Decimal(row["reserve_usd"]), independent_reserve)

    def test_last_price_row_refuses_before_summary(self):
        self.packet[2][-1]["mark_usd"] = "0.01"
        self.assert_rejected("prices mark_usd differs")

    def test_missing_and_duplicate_keys_in_all_tables(self):
        for index, label in enumerate(("funds", "rights", "prices")):
            with self.subTest(table=label):
                self.packet = deepcopy((self.funds, self.rights, self.prices))
                self.packet[index].pop()
                self.assert_rejected(f"{label} keys: missing=1")
                self.packet[index].append(self.packet[index][0].copy())
                self.assert_rejected(f"duplicate_or_empty_key: {label}")

    def test_coordinated_omission_cannot_shrink_authorized_scope(self):
        funds, _, prices = self.packet
        omitted = next(row for row in prices if row["trade_side"] == "BUY")
        prices.remove(omitted)
        fund = next(row for row in funds if row["model"] == omitted["model"])
        reduction = Decimal(omitted["quantity"]) * Decimal(omitted["limit_usd"]) * Decimal("1.0003")
        fund["rows"] = str(int(fund["rows"]) - 1)
        fund["nonzero"] = str(int(fund["nonzero"]) - 1)
        fund["reserve_usd"] = format(Decimal(fund["reserve_usd"]) - reduction, "f")
        fund["unused_usd"] = format(Decimal(fund["unused_usd"]) + reduction, "f")
        self.assert_rejected("funds rows differs")

    def test_wrong_version_on_each_feed(self):
        for index, field, label in (
            (0, "targets_sha256", "funds"),
            (1, "queue_sha256", "rights"),
            (2, "account_sha256", "prices"),
        ):
            with self.subTest(table=label):
                self.packet = deepcopy((self.funds, self.rights, self.prices))
                self.packet[index][0][field] = "f" * 64
                self.assert_rejected(f"{label} keys")

    def test_other_book_versions_are_refused_with_same_security(self):
        rights = self.packet[1]
        h_fe = next(row for row in rights if row["model"] == "H" and row["action"] == "STOP")
        b_fe = next(row for row in rights if row["model"] == "B" and row["action"] == "STOP")
        self.assertEqual(h_fe["security_id"], b_fe["security_id"])
        for field in sol2.VERSIONS:
            b_fe[field] = h_fe[field]
        self.assert_rejected("rights keys")

    def test_zero_fe_is_mandatory_and_cannot_lose_stop(self):
        rights = self.packet[1]
        b_fe = next(row for row in rights if row["model"] == "B" and row["action"] == "STOP")
        self.assertEqual(Decimal(b_fe["amount_usd"]), 0)
        rights.remove(b_fe)
        self.assert_rejected("rights keys: missing=1")
        rights.append(b_fe)
        b_fe["action"] = "PRESERVE"
        self.assert_rejected("rights action differs")

    def test_right_identity_and_amount_are_fixed(self):
        row = self.packet[1][-1]
        original = row["planned_date"]
        row["planned_date"] = "2020-03-02"
        self.assert_rejected("rights keys")
        row["planned_date"] = original
        row["amount_usd"] = format(Decimal(row["amount_usd"]) + 1, "f")
        self.assert_rejected("rights amount_usd differs")

    def test_unknowns_cannot_be_substituted(self):
        for table, field, value, label in (
            (1, "actual_credit", "0", "rights"),
            (1, "actual_available", "YES", "rights"),
            (2, "actual_depth", "0", "prices"),
            (2, "actual_execution", "FILLED", "prices"),
        ):
            with self.subTest(field=field):
                self.packet = deepcopy((self.funds, self.rights, self.prices))
                self.packet[table][0][field] = value
                self.assert_rejected(f"{label} {field} differs")

    def test_positive_arithmetic_stays_closed_and_replays(self):
        first = sol2.preflight(ROOT, *self.packet)
        for rows in self.packet:
            rows.reverse()
        self.packet[0][0]["cash_before_usd"] += "00"
        self.assertEqual(sol2.preflight(ROOT, *self.packet), first)
        self.assertEqual(self.packet[0][0]["cash_before_usd"], self.funds[-1]["cash_before_usd"] + "00")

    def test_invalid_decimal_and_quantity_schema_are_refused(self):
        self.packet[2][0]["limit_usd"] = "1e1"
        self.assert_rejected("invalid_decimal")
        self.packet[2][0]["limit_usd"] = self.prices[0]["limit_usd"]
        self.packet[2][0]["quantity"] += ".0"
        self.assert_rejected("prices quantity differs")
        self.packet[2][0]["quantity"] = int(self.prices[0]["quantity"])
        self.assert_rejected("prices row has invalid fields")

    def test_arithmetic_would_refuse_a_different_buy_fee(self):
        with patch.object(sol2, "BUY_WITH_FEE", Fraction(1)):
            with self.assertRaisesRegex(ValueError, "limit reserve"):
                sol2.preflight(ROOT, *self.packet)

    def test_tampered_source_leaves_output_absent(self):
        pins = json.loads((sol2.HERE / "input_pins.json").read_text(encoding="utf-8"))["files"]
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            for name in pins:
                target = root / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes((ROOT / name).read_bytes())
            with (root / sol2.TICKETS).open("ab") as stream:
                stream.write(b"\n")
            output = root / "out"
            with self.assertRaisesRegex(ValueError, "input_hash"):
                sol2.run(root, output)
            self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
