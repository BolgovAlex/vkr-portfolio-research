import csv
import importlib.util
import json
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from analysis import _rate_summary, bucket
from fills import AMOUNTS, costs, inspect_order, inspect_package
from run import build, run, summarize

ROOT = HERE.parents[4]


def order(**edits):
    row = dict(model="H", step="72", key="T000", initial="10", conditional="10", sent="10", filled="10",
               mark="1000", limit="1001", required="0", price="1001")
    row.update(edits)
    return row


class SmallTests(unittest.TestCase):
    def test_importlib_public_api_and_exact_integer_costs(self):
        spec = importlib.util.spec_from_file_location("r113_fills", HERE / "fills.py")
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        sample = order()
        copy = dict(sample)
        result = mod.costs([sample])
        self.assertEqual(result, (100100000, 100000000, 30030, 100000))
        self.assertTrue(all(type(number) is int for number in result))
        self.assertEqual(sample, copy)

    def test_sales_have_opposite_price_sign(self):
        sale = order(key="T001", initial="-20", conditional="-20", sent="-20", filled="-20", limit="999", price="1002")
        self.assertEqual(costs([sale]), (200400000, 200000000, 60120, -400000))
        self.assertEqual(costs([sale, order()])[-1], -300000)
        self.assertEqual(costs([dict(sale, price="999")])[-1], 200000)

    def test_mandatory_sale_failure_cancels_buys_and_keeps_other_sales(self):
        fail = order(key="T001", initial="-20", conditional="-20", sent="-20", filled="0",
                     limit="999", price="998", required="1")
        sale = order(key="T002", initial="-5", conditional="-5", sent="-5", filled="-5", limit="999", price="999")
        cancel = order(conditional="8", sent="0", filled="0", price="")
        gate, rows = inspect_package([fail, sale, cancel])
        self.assertEqual(gate, "SALE_FAILED")
        self.assertEqual((rows[0]["gap"], rows[0]["gross"], rows[2]["conditional"], rows[2]["price"]), (2, 0, 8, None))
        self.assertEqual(costs([fail, sale, cancel]), costs([sale]))
        with self.assertRaisesRegex(ValueError, "^STOP"):
            costs([fail, sale, order()])

    def test_all_sales_with_no_guarantee_does_not_release_buys(self):
        sale = order(key="T001", initial="-5", conditional="-5", sent="-5", filled="-5",
                     limit="999", price="1001", required="")
        blocked = order(conditional="0", sent="0", filled="0", price="", required="")
        self.assertEqual(inspect_package([sale, blocked])[0], "NO_GUARANTEE")
        self.assertEqual(costs([sale, blocked]), costs([sale]))
        with self.assertRaisesRegex(ValueError, "^STOP"):
            costs([sale, order(conditional="7", sent="0", filled="0", price="", required="")])

    def test_no_execution_and_unknown_are_distinct(self):
        rejected = order(mark="996", limit="996", price="997", filled="0")
        self.assertEqual(costs([rejected]), (0, 0, 0, 0))
        self.assertEqual(costs([]), (0, 0, 0, 0))
        with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
            costs([dict(rejected, price="")])
        self.assertIsNone(_rate_summary([])["slippage_bp"])
        self.assertEqual(_rate_summary([])["rate_reason"], "NO_FILLED_VALUE")

    def test_csv_types_group_and_limit_structure(self):
        for bad in (order(mark=1000), order(initial="10.0"), order(filled="3"), order(filled="0"),
                    order(limit="1000"), order(conditional="0", sent="0", filled="0"), order(required="1")):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "^STOP"):
                costs([bad])
        for rows in ([order(), order()], [order(), order(key="T001", step="73")],
                     [order(), order(key="T001", model="M")]):
            with self.subTest(rows=rows), self.assertRaisesRegex(ValueError, "^STOP"):
                costs(rows)

    def test_tick_boundary_for_both_sides_matches_exact_rational(self):
        marks = (701, 999, 1000, 2499, 2500, 4999, 5000)
        self.assertEqual([bucket(m) for m in marks], ["LT_10", "LT_10", "10_25", "10_25", "25_50", "25_50", "GE_50"])
        for mark in marks:
            cap = mark // 1000
            for sign in (-1, 1):
                for deviation in (-1, cap, cap + 1):
                    quantity = str(10 * sign)
                    admitted = deviation * 1000 <= mark
                    row = order(mark=str(mark), limit=str(mark + sign * cap), initial=quantity, sent=quantity,
                                conditional=quantity, price=str(mark + sign * deviation), filled=quantity if admitted else "0")
                    quote = inspect_order(row)
                    self.assertEqual(bool(quote["filled"]), admitted)

    def test_fees_and_absolute_cost_use_mark_weights(self):
        buy = inspect_order(order())
        sale = inspect_order(order(key="T001", initial="-20", conditional="-20", sent="-20", filled="-20",
                                   limit="999", price="1001"))
        row = _rate_summary([buy, sale])
        self.assertEqual((row["slippage"], row["absolute_slippage"]), (-100000, 300000))
        self.assertEqual(row["slippage_bp"], Fraction(-10, 3))
        self.assertEqual(row["absolute_slippage_bp"], 10)
        self.assertEqual(row["signed_p50_bp"], -10)
        self.assertEqual(row["absolute_p50_bp"], 10)


class PublishedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables = build(ROOT)
        cls.summary = summarize(cls.tables, ROOT)

    def test_all_source_rows_and_exact_cost_schema(self):
        self.assertEqual((self.summary["tape_rows"], self.summary["decision_steps"]), (15188, 1584))
        self.assertEqual((self.summary["all_orders"], self.summary["all_fills"]), (7335, 5989))
        self.assertEqual(self.summary["zero_turnover_steps"], 159)
        cost = next(row for row in self.tables["costs"] if row["model"] == "M" and row["step"] == 72)
        self.assertEqual(tuple(cost), ("model", "step", *AMOUNTS))
        self.assertEqual(tuple(cost[field] for field in AMOUNTS), (67940570000, 67940600000, 20382171, -30000))

    def test_gate_examples_and_conservation(self):
        self.assertEqual(self.summary["no_guarantee_all_sales_filled"], {"B": 267, "H": 202, "M": 7})
        self.assertEqual(self.summary["failed_sales_with_buy_cancellation"], {"B": 17, "H": 27, "M": 63})
        buy = self.summary["phase_totals"]["BUY"]
        self.assertEqual(buy["initial_shares"], buy["limit_trim_shares"] + buy["no_guarantee_shares"] +
                         buy["sale_cancel_shares"] + buy["price_reject_shares"] + buy["filled_shares"])
        self.assertEqual((buy["sale_cancel_rows"], buy["price_reject_rows"]), (556, 641))
        failed = next(row for row in self.tables["steps"] if (row["model"], row["step"]) == ("M", 80))
        self.assertEqual((failed["buy_sale_cancel_shares"], failed["sell_filled_rows"]), (1119, 3))

    def test_published_prices_tick_zero_nominal_and_biggest_cent(self):
        bands = self.summary["tick_checks"]
        self.assertEqual([row["initial_rows"] for row in bands], [1739, 8989, 1980, 8])
        self.assertEqual([row["sent_rows"] for row in bands], [882, 4957, 1496, 0])
        self.assertEqual(self.summary["same_integer_offers_changed"], 0)
        self.assertEqual(self.summary["one_cent_more_boundary_offers"], 1057)
        cases = self.summary["largest_one_cent_cases"]
        self.assertEqual([(r["model"], r["step"], r["mark"], r["price"]) for r in cases],
                         [("H", 369, 701, None), ("M", 369, 701, None)])
        self.assertTrue(all(r["extra_cent_gain_bp"] == Fraction(10000, 701) for r in cases))

    def test_block_turnover_uses_mean_nav_and_signed_loss(self):
        self.assertEqual(len(self.tables["blocks"]), 132)
        first = self.tables["blocks"][0]
        self.assertEqual((first["model"], first["first_step"], first["last_step"]), ("H", 72, 83))
        self.assertEqual(first["turnover_two_sided"], Fraction(12 * first["gross"], first["sum_nav_before"]))
        self.assertEqual(first["loss_signed"], 1 - Fraction(first["nav_after"], first["nav_before"]))
        self.assertEqual(len(self.tables["rates"]), 405)

    def test_public_csv_schema_and_unknown_without_fake_offer(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "output"
            run(ROOT, out)
            with (out / "costs.csv").open(newline="", encoding="utf-8") as file:
                reader = csv.DictReader(file)
                self.assertEqual(tuple(reader.fieldnames or ()), ("model", "step", *AMOUNTS))
                self.assertEqual(len(list(reader)), 1584)
            with (out / "examples.csv").open(newline="", encoding="utf-8") as file:
                case = next(row for row in csv.DictReader(file) if row["example"] == "MAX_ONE_CENT")
            self.assertEqual((case["price_state"], case["price"]), ("NOT_OPENED", ""))
            summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual((summary["market_run"], summary["real_order_book_depth"]), ("STOP", "UNKNOWN"))
            self.assertEqual(len(list(out.iterdir())), 9)
