import json
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

ROLE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROLE))

from rotation import InputIssue, audit_rows, read_orders, reduction_frontier, split_turnover
from run import calculate, load_data, write_results


ROOT = ROLE.parents[4]


class RotationTests(unittest.TestCase):
    def test_components_and_signs(self):
        examples = (
            (10, 5, 3, 5, 6, 4),
            (7, 13, 4, 6, 0, 14),
            (7, 13, 9, 6, 6, 8),
            (5, 5, 5, 0, 10, 0),
            (11, 0, 0, 11, 0, 0),
            (0, 11, 11, 11, 0, 0),
        )
        for p, s, f, net, extra, exchange in examples:
            with self.subTest(p=p, s=s, f=f):
                result = split_turnover(p, s, f)
                self.assertEqual(result["net_micro"], p - s)
                self.assertEqual(result["net_move_micro"], net)
                self.assertEqual(result["mandatory_add_micro"], extra)
                self.assertEqual(result["exchange_micro"], exchange)
                self.assertEqual(result["minimum_micro"], net + extra)
                self.assertEqual(result["gross_micro"], net + extra + exchange)

    def test_mandatory_amount_cannot_exceed_sales(self):
        for values in ((4, 2, 3), (-1, 0, 0), (3, 7, -1), (3, -1, 0)):
            with self.subTest(values=values), self.assertRaises(ValueError):
                split_turnover(*values)

    def test_partial_refused_and_unsubmitted_holdings(self):
        orders = {
            "X": dict(held="4", sent="-4", filled="-1", close_cents="10000", fee_micro="30000", required_exit="True"),
            "Y": dict(held="3", sent="-3", filled="0", close_cents="UNKNOWN", fee_micro="0", required_exit="True"),
        }
        lots = {"X": (4, 3, 10_000), "Y": (3, 3, 3_000), "Z": (2, 2, 5_000)}
        result = read_orders(orders, lots, "test")
        self.assertEqual(result["mandatory_sales_micro"], 100_000_000)
        self.assertEqual(result["exchange_micro"], 0)
        self.assertEqual((result["mandatory_filled_orders"], result["mandatory_partial_orders"]), (1, 1))
        self.assertEqual((result["refused_orders"], result["mandatory_refused_orders"]), (1, 1))
        self.assertEqual(result["unsubmitted_held_positions"], 1)
        lots["Z"] = (2, 1, 5_000)
        with self.assertRaises(InputIssue):
            read_orders(orders, lots, "test")


class FrontierTests(unittest.TestCase):
    def setUp(self):
        self.batches = [
            dict(model="B", signal=f"0{i}", execution=f"1{i}", gross_ratio=Fraction(gross, 100),
                 exchange_ratio=Fraction(exchange, 100), nav_before_micro=nav)
            for i, (gross, exchange, nav) in enumerate(((10, 4, 600), (20, 7, 300), (3, 1, 800)))
        ]

    def test_minimum_count_with_a_partial_last_cut(self):
        out, witness = reduction_frontier(self.batches, Fraction(23, 100))
        self.assertEqual(out["minimum_changed_batches"], 2)
        self.assertEqual(out["capacity_before_minimum_ratio"], Fraction(7, 100))
        self.assertEqual(out["exchange_fraction_to_remove"], Fraction(5, 6))
        self.assertEqual(out["witness_remaining_turnover_ratio"], Fraction(23, 100))
        self.assertEqual([row["witness_removed_micro"] for row in witness], [21, 18, 0])

    def test_exact_capacity_and_no_change_at_the_limit(self):
        for target, expected in ((Fraction(22, 100), 2), (Fraction(33, 100), 0), (Fraction(21, 100), 3)):
            with self.subTest(target=target):
                out, _ = reduction_frontier(self.batches, target)
                self.assertEqual(out["minimum_changed_batches"], expected)
                self.assertEqual(out["witness_remaining_turnover_ratio"], target)

    def test_impossible_below_floor(self):
        out, witness = reduction_frontier(self.batches, Fraction(1, 5))
        self.assertEqual(out["floor_ratio"], Fraction(21, 100))
        self.assertEqual(out["relaxation_status"], "INFEASIBLE")
        self.assertIsNone(out["minimum_changed_batches"])
        self.assertIsNone(out["witness_remaining_turnover_ratio"])
        self.assertFalse(any(row["witness_removed_ratio"] for row in witness))


class LockedDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.receipt, cls.tables = calculate(ROOT)

    def test_all_batches_and_gross_control(self):
        r = self.receipt
        self.assertEqual(r["status"], "OK")
        self.assertEqual((r["batch_count"], r["two_way_nav_checks"]), (36, 36))
        self.assertEqual((r["filled_orders"], r["refused_orders"], r["mandatory_filled_orders"]), (409, 22, 90))
        self.assertEqual(r["unsubmitted_held_positions"], 78)
        self.assertEqual([row["gross_micro"] for row in self.tables["annual"]], [890_870_620_000, 611_265_100_000, 636_872_990_000])
        for row in self.tables["rotation"]:
            self.assertEqual(row["nav_before_micro"], row["nav_incoming_micro"])
            self.assertEqual(row["gross_ratio"], row["net_move_ratio"] + row["mandatory_add_ratio"] + row["exchange_ratio"])

    def test_same_calendars_and_signed_top_dates(self):
        calendar = self.tables["calendar"]
        names = ("net_move", "mandatory_add", "exchange")
        for row in calendar:
            for suffix in ("pp", "ytd_pp", "micro", "ytd_micro"):
                self.assertEqual(row[f"gross_{suffix}"], sum(row[f"{name}_{suffix}"] for name in names))
        for pair in ("B-M", "B-H", "H-M"):
            months = [r for r in calendar if r["pair"] == pair]
            self.assertEqual(len(months), 12)
            self.assertEqual(months[-1]["calendar_close"], "2020-12-30")
        b_m = [row for row in self.tables["largest"] if row["pair"] == "B-M" and row["part"] == "gross"]
        self.assertEqual([r["execution"] for r in b_m if r["sign"] == "POSITIVE"], ["2020-12-01", "2020-05-01", "2020-07-01"])
        self.assertEqual([r["execution"] for r in b_m if r["sign"] == "NEGATIVE"], ["2020-03-02", "2020-10-01", "2020-04-01"])
        final = next(row for row in calendar if (row["pair"], row["month"]) == ("B-M", "2020-12"))
        self.assertEqual(format(final["gross_ytd_pp"], ".12f"), "220.489507366047")

    def test_strict_witness_gap_and_statuses(self):
        b, h = self.tables["limits"]
        self.assertEqual((b["minimum_changed_batches"], h["minimum_changed_batches"]), (5, 0))
        self.assertEqual((b["observed_turnover_status"], h["observed_turnover_status"]), ("FAIL", "PASS"))
        self.assertLess(b["capacity_before_minimum_ratio"], b["required_reduction_ratio"])
        self.assertGreaterEqual(b["capacity_at_minimum_ratio"], b["required_reduction_ratio"])
        for row in (b, h):
            selected = [part for part in self.tables["witness"] if part["model"] == row["model"]]
            self.assertTrue(all(0 <= part["witness_removed_ratio"] <= part["exchange_capacity_ratio"] for part in selected))
            self.assertEqual(sum(part["witness_removed_ratio"] for part in selected), row["required_reduction_ratio"])
            self.assertEqual(sum(part["witness_removed_ratio"] > 0 for part in selected), row["minimum_changed_batches"])
            self.assertEqual(row["trading_feasibility"], "UNKNOWN")
        self.assertEqual(self.receipt["control_ec_admission"], "NOT_GRANTED")

    def test_input_order_is_irrelevant(self):
        data = load_data(ROOT)
        reversed_data = {name: list(reversed(rows)) for name, rows in data.items()}
        self.assertEqual(audit_rows(data), audit_rows(reversed_data))


class CustodyTests(unittest.TestCase):
    def test_unknown_input_and_wrong_hash_have_receipts(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            receipt, tables = calculate(root)
            self.assertEqual(receipt["status"], "UNKNOWN")
            output = root / "out"
            write_results(output, receipt, tables)
            self.assertEqual(json.loads((output / "receipt.json").read_text())["status"], "UNKNOWN")
            self.assertEqual({path.name for path in output.iterdir()}, {"receipt.json", "section.md"})
            missing = root / receipt["issues"][0]["key"]
            missing.parent.mkdir(parents=True)
            missing.write_text("changed\n")
            receipt, tables = calculate(root)
            self.assertEqual(receipt["status"], "STOP")
            self.assertFalse(tables)


if __name__ == "__main__":
    unittest.main()
