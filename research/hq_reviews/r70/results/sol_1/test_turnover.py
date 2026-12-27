import json
import sys
import tempfile
import unittest
from fractions import Fraction as F
from pathlib import Path

ROLE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROLE))

from books import Batch, Book, Issue, archive_package, compare_orders, positions_after, trade_class
from report import aligned, status, turnover
from run import calculate, write


ROOT = ROLE.parents[4]


class ArithmeticTests(unittest.TestCase):
    def test_compare_keys_and_directions(self):
        buy = dict(field_2="2", field_3="100")
        self.assertEqual(compare_orders(buy, None, "TEST")[-1], "LOCAL_ONLY")
        self.assertEqual(compare_orders(None, buy, "TEST")[-1], "SUBMITTED_ONLY")
        self.assertEqual(compare_orders(buy, buy, "TEST")[-1], "MATCH")
        self.assertEqual(compare_orders(buy, dict(field_2="-2", field_3="100"), "TEST")[-1], "SIDE_CHANGED")
        self.assertEqual(compare_orders(buy, dict(field_2="3", field_3="100"), "TEST")[-1], "QUANTITY_CHANGED")
        self.assertEqual(compare_orders(buy, dict(field_2="2", field_3="99.75"), "TEST")[-1], "LIMIT_CHANGED")

    def test_position_counts_and_quantity_changes(self):
        before = {"TEST_A": 4, "TEST_B": 3}
        change = {"TEST_A": -1, "TEST_C": 2}
        ok, count, ambiguous = positions_after(before, change, 2, 3, {"TEST_A": 6, "TEST_B": 3, "TEST_C": 2})
        self.assertTrue(ok)
        self.assertEqual(count, 3)
        self.assertEqual(ambiguous, {"TEST_A"})
        self.assertEqual(trade_class(4, -1, "TEST_A" not in ambiguous), "unknown")
        self.assertFalse(positions_after(before, change, 3, 3)[0])
        self.assertFalse(positions_after(before, {"TEST_A": -5}, 2, 1)[0])

    def test_classes_are_distinct(self):
        changes = [(0, 3), (2, 4), (5, -2), (5, -5)]
        self.assertEqual([trade_class(*pair) for pair in changes], ["entry", "increase", "reduce", "exit"])
        self.assertEqual(trade_class(0, 3, False), "unknown")

    def test_incomplete_holdings_do_not_turn_a_purchase_into_a_known_entry(self):
        daily = {
            "2020-01-30": dict(position_count="2"),
            "2020-01-31": dict(position_count="3", nav_usd="100", unsettled_sales_usd="0"),
        }
        order = {"TEST_C": dict(field_2="1", field_3="11")}
        fills = {"TEST_C": dict(field_3="1", field_4="10", field_5="0.003")}
        batch, tape = archive_package("2020", "B", "2020-01-30", "2020-01-31", daily,
                                      {"TEST_A": 3}, None, True, order, order, fills, dict(lines="1"))
        self.assertEqual(tape[0]["trade_class"], "unknown")
        self.assertIsNone(tape[0]["before_shares"])
        self.assertEqual(batch.classes["unknown"], 10)
        self.assertEqual(batch.classes["entry"], 0)

    def test_mean_and_proxy_cannot_replace_strict_value(self):
        batch = Batch("2019-12-31", "2020-01-02", F(80), F(20), F(3, 100), F(110), None, "TEST",
                      {"entry": F(80), "exit": F(20)}, {})
        book = Book("TEST", "2020", "B", {"2019-12-31": F(100), "2020-01-02": F(110)}, (batch,), "TEST")
        row = turnover(book)[0]
        self.assertEqual(row["initial_ratio"], 1)
        self.assertEqual(row["mean_with_start_ratio"], F(20, 21))
        self.assertEqual(row["mean_without_start_ratio"], F(10, 11))
        self.assertEqual(row["pre_proxy_ratio"], F(10_000, 11_003))
        self.assertIsNone(row["pre_proved_ratio"])
        self.assertEqual(row["strict_status"], "UNKNOWN")
        self.assertEqual(status(F(25)), "PASS")
        self.assertEqual(status(F(25001, 1000)), "FAIL")

    def test_equal_aggregate_mark_can_hide_distinct_pretrade_marks(self):
        buys_and_sales = (1, -1)
        after = (2, 1)
        nominal = (10, 10)
        different_marks = (11, 8)
        self.assertEqual(sum(q * p for q, p in zip(after, nominal)), sum(q * p for q, p in zip(after, different_marks)))
        self.assertEqual(sum(q * (mark - price) for q, mark, price in zip(buys_and_sales, different_marks, nominal)), 3)

    def test_calendar_mismatch_cannot_be_silently_removed(self):
        a = Book("TEST", "2020", "B", {"2019-12-31": F(1), "2020-01-02": F(1)}, (), "TEST")
        b = Book("TEST", "2020", "M", {"2019-12-31": F(1), "2020-01-03": F(1)}, (), "TEST")
        with self.assertRaises(Issue):
            aligned(a, b)


class LockedDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.receipt, cls.output = calculate(ROOT)

    def test_saved_local_packages_and_class_totals(self):
        r = self.receipt
        self.assertEqual(r["status"], "OK")
        self.assertEqual((r["archive_batch_count"], r["archive_checked_orders"]), (108, 1412))
        self.assertEqual((r["archive_fills"], r["archive_no_fill_rows"], r["archive_local_order_differences"]), (1387, 25, 0))
        self.assertEqual(r["archive_unknown_fill_classes"], 0)
        for row in self.output["annual"]:
            categories = ("entry", "increase", "reduce", "exit", "unknown")
            self.assertEqual(row["gross_usd"], sum(row[f"{name}_usd"] for name in categories))
            self.assertEqual(sum(row[f"{name}_fraction_of_gross"] for name in categories), 1)

    def test_archived_mean_and_source_status(self):
        r = self.receipt
        self.assertEqual((r["archived_mean_with_start_matches"], r["archived_mean_without_start_matches"]), (9, 0))
        self.assertEqual((r["archive_proved_pre_nav_batches"], r["current_proved_pre_nav_batches"]), (9, 36))
        old = [row for row in self.output["annual"] if row["version"] == "ARCHIVE"]
        self.assertTrue(all(row["pre_proved_ratio"] is None and row["end"].endswith("-12-31") for row in old))
        self.assertEqual({row["source_status"] for row in old if row["year"] == "2020"}, {"ABSENT"})
        a = next(row for row in old if (row["year"], row["model"]) == ("2020", "B"))
        self.assertEqual(a["archived_reported_ratio"], F("8.084077663219"))

    def test_attribution_and_signed_cap(self):
        for row in self.output["pair_batches"]:
            categories = ("entry", "increase", "reduce", "exit", "unknown")
            self.assertEqual(row["pre_proxy_gap_pp"], sum(row[f"{name}_pre_proxy_gap_pp"] for name in categories))
            self.assertEqual(row["gross_gap_usd"], sum(row[f"{name}_gap_usd"] for name in categories))
        for row in self.output["pairs"]:
            expected = "PASS" if row["pair"] == "H-M" else "FAIL"
            for base in ("initial", "mean_with_start", "mean_without_start", "pre_proxy"):
                self.assertEqual(row[f"{base}_check"], expected)
            self.assertEqual(row["pre_proved_check"], expected if row["version"] == "R68" else "UNKNOWN")

    def test_common_2020_effects_add_to_the_published_difference(self):
        by_book = self.output["versions"]
        self.assertEqual({row["common_marks"] for row in by_book}, {253})
        self.assertEqual({row["common_end"] for row in by_book}, {"2020-12-30"})
        self.assertEqual({row["archive_full_end"] for row in by_book}, {"2020-12-31"})
        self.assertTrue(all(row["first_nav_gap_usd"] == 0 for row in by_book))
        bm = next(row for row in self.output["version_pairs"] if row["pair"] == "B-M")
        self.assertEqual(bm["gross_delta_usd"], F("1398.55"))
        self.assertEqual(format(bm["common_version_effect_pp"], ".12f"), "1.177676820698")
        self.assertEqual(bm["nominal_effect_pp"] + bm["nav_effect_pp"], bm["common_version_effect_pp"])
        self.assertEqual(bm["archive_calendar_effect_pp"] + bm["archive_definition_effect_pp"] + bm["common_version_effect_pp"],
                         bm["total_effect_to_r68_s01_pp"])


class CustodyTests(unittest.TestCase):
    def test_missing_and_changed_hash_are_distinct(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            receipt, output = calculate(root)
            self.assertEqual(receipt["status"], "UNKNOWN")
            write(root / "out", receipt, output)
            self.assertEqual(json.loads((root / "out/receipt.json").read_text())["status"], "UNKNOWN")
            missing = root / receipt["issues"][0]["key"]
            missing.parent.mkdir(parents=True)
            missing.write_text("changed\n")
            receipt, output = calculate(root)
            self.assertEqual(receipt["status"], "STOP")
            self.assertFalse(output)


if __name__ == "__main__":
    unittest.main()
