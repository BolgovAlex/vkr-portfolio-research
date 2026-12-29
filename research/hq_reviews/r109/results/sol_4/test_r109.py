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

from execution_costs import (
    COST_FIELDS, LEDGER_FIELDS, ORDER_FIELDS, PREVIOUS_FIELDS, analyze, classify, price_bucket, ratio,
)
from run import R109, read_rows, run, summarize

ROOT = HERE.parents[4]


def order(**overrides):
    record = dict(initial=10, conditional=10, sent=10, filled=10, mark=1000, limit=1001, price=1001, required=0)
    record.update(overrides)
    return record


class StaticTests(unittest.TestCase):
    def test_importlib_public_module_without_installation(self):
        spec = importlib.util.spec_from_file_location("r109_static", HERE / "execution_costs.py")
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertEqual(mod.price_bucket(1000), "10_25")

    def test_buy_touches_limit_and_has_positive_adverse_cost(self):
        row = classify(order(), "ADMITTED")
        assert row is not None
        self.assertEqual(row["outcome"], "ADVERSE")
        self.assertEqual(row["pricing"]["limit_touch_rows"], 1)
        self.assertEqual(row["cost"], dict(orders=1, fills=1, gross=100100000, mark_value=100000000,
                                           fee=30030, slippage=100000))

    def test_refused_buy_has_offer_and_zero_realized_amounts(self):
        row = classify(order(mark=999, limit=999, price=1000, filled=0), "ADMITTED")
        assert row is not None
        self.assertEqual(row["outcome"], "REJECTED")
        self.assertEqual(row["flow"]["price_reject_shares"], 10)
        self.assertEqual(row["pricing"]["price_reject_quote_gap"], 100000)
        self.assertEqual(row["pricing"]["cap_micro"], 0)
        self.assertEqual(row["cost"], dict(orders=1, fills=0, gross=0, mark_value=0, fee=0, slippage=0))

    def test_sale_boundary_and_sign(self):
        sell = order(initial=-10, conditional=-10, sent=-10, filled=-10, limit=999, price=999, required=1)
        adverse = classify(sell, "ADMITTED")
        better = classify(dict(sell, price=1002), "ADMITTED")
        denied = classify(dict(sell, price=998, filled=0), "SALE_FAILED")
        assert adverse is not None and better is not None and denied is not None
        self.assertEqual((adverse["obligation"], adverse["pricing"]["limit_touch_rows"]), ("REQUIRED", 1))
        self.assertEqual((adverse["cost"]["slippage"], better["cost"]["slippage"]), (100000, -200000))
        self.assertEqual(denied["flow"]["price_reject_rows"], 1)

    def test_condition_cut_cancel_and_stop_preserve_distinct_causes(self):
        row = classify(order(initial=20, conditional=13, sent=0, filled=0, price=None), "SALE_FAILED")
        assert row is not None
        self.assertEqual(row["flow"]["limit_cut_shares"], 7)
        self.assertEqual(row["flow"]["limit_cut_to_zero_rows"], 0)
        self.assertEqual(row["flow"]["sale_cancel_shares"], 13)
        self.assertEqual(row["flow"]["price_reject_rows"], 0)
        self.assertIsNone(row["pricing"])
        blocked = classify(order(conditional=0, sent=0, filled=0, price=None, required=None), "NO_GUARANTEE")
        assert blocked is not None
        self.assertEqual((blocked["flow"]["no_guarantee_shares"], blocked["flow"]["limit_cut_shares"]), (10, 0))

    def test_price_buckets_and_bps_percent_scale(self):
        self.assertEqual([price_bucket(mark) for mark in (999, 1000, 2499, 2500, 4999, 5000)],
                         ["LT_10", "10_25", "10_25", "25_50", "25_50", "GE_50"])
        basis_points, percent = ratio(1, 766, 10_000), ratio(1, 766, 100)
        assert basis_points is not None and percent is not None
        self.assertEqual(Fraction(basis_points), 100 * Fraction(percent))
        self.assertIsNone(ratio(0, 0))
        self.assertEqual(ratio(0, 1), "0")

    def test_integral_quote_boundary_equal_to_exact_nominal_cutoff(self):
        for mark in (766, 999, 1000, 1030, 1999, 2500, 5000):
            for sign in (-1, 1):
                for cent in (mark // 1000, mark // 1000 + 1):
                    quantity = 10 * sign
                    admitted = 1000 * cent <= mark
                    row = order(initial=quantity, conditional=quantity, sent=quantity,
                                filled=quantity if admitted else 0, mark=mark,
                                limit=mark + sign * (mark // 1000), price=mark + sign * cent)
                    measured = classify(row, "ADMITTED")
                    assert measured is not None
                    self.assertEqual(measured["cost"]["fills"], int(admitted))

    def test_missing_is_unknown_and_invalid_is_stop(self):
        for row in (order(price=None), order(limit=None), order(required=None), order(initial=None)):
            with self.subTest(row=row), self.assertRaisesRegex(ValueError, "^UNKNOWN"):
                classify(row, "ADMITTED")
        for row in (order(filled=1), order(filled=0), order(sent=1, filled=1), order(limit=1002),
                    order(required=1), order(initial=True), order(price=1001.0)):
            with self.subTest(row=row), self.assertRaisesRegex(ValueError, "^STOP"):
                classify(row, "ADMITTED")

    def test_row_with_no_initial_proposal_is_excluded(self):
        zero = order(initial=0, conditional=0, sent=0, filled=0, limit=None, price=None)
        self.assertIsNone(classify(zero, "ADMITTED"))
        with self.assertRaisesRegex(ValueError, "^STOP"):
            classify(dict(zero, price=1000), "ADMITTED")


class PublishedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        base = ROOT / R109 / "shared"
        cls.ledger = list(read_rows(base / "ledger.csv", LEDGER_FIELDS))
        cls.orders = list(read_rows(base / "orders.csv.gz", ORDER_FIELDS))
        cls.previous = list(read_rows(base / "previous.csv", PREVIOUS_FIELDS))
        cls.result = analyze(cls.ledger, cls.orders, cls.previous)
        cls.summary = summarize(cls.result, ROOT)

    def test_exact_cost_schema_and_all_chain_sums(self):
        costs = self.result["costs"]
        self.assertEqual(len(costs), 12)
        self.assertEqual(tuple(costs[0]), ("model", "budget", *COST_FIELDS))
        self.assertEqual(tuple(costs[0][field] for field in COST_FIELDS),
                         (2476, 2047, 16645493120000, 16644890300000, 4993647936, -6643720000))
        totals = {(row["model"], row["budget"]): row for row in costs}
        for key, total in totals.items():
            sides = [r for r in self.result["rates"] if (r["model"], r["budget"]) == key and r["side"] != "ALL"]
            self.assertEqual(len(sides), 2)
            for field in COST_FIELDS:
                self.assertEqual(total[field], sum(r[field] for r in sides))

    def test_quantities_and_stop_in_the_delivered_tape(self):
        self.assertEqual(self.result["input_order_rows"], 73579)
        self.assertEqual(len(self.result["steps"]), 7200)
        self.assertEqual(self.summary["known_model_stop_steps"], 1744)
        self.assertEqual(self.summary["zero_turnover_steps"], 46)
        buy = self.summary["phase_totals"]["BUY"]
        self.assertEqual((buy["sale_cancel_rows"], buy["sale_cancel_shares"]), (4322, 1089820))
        self.assertEqual((buy["price_reject_rows"], buy["price_reject_shares"]), (3887, 1233049))
        self.assertEqual(buy["initial_shares"], buy["limit_cut_shares"] + buy["no_guarantee_shares"] +
                         buy["sale_cancel_shares"] + buy["price_reject_shares"] + buy["filled_shares"])
        self.assertEqual(self.summary["mandatory_sales"]["price_reject_rows"], 1017)
        self.assertTrue(all(r["slippage_bp_exact"] is None for r in self.result["steps"] if not r["mark_value"]))

    def test_tick_zero_and_required_target_example(self):
        low = self.summary["combined_price_buckets"][0]
        self.assertEqual((low["sent_rows"], low["limit_touch_rows"], low["price_reject_rows"]), (595, 291, 159))
        self.assertEqual((low["adverse_fill_rows"], low["effective_cap_bp_exact"]), (0, "0"))
        self.assertIsNone(low["adverse_fill_bp_exact"])
        examples = {(r["budget"], r["key"]): r for r in self.result["examples"]}
        self.assertEqual(examples["0", "T001"]["price_status"], "REJECTED")
        self.assertEqual(examples["0", "T005"]["price_status"], "ADVERSE")
        self.assertEqual(examples["1", "T061"]["price_status"], "REJECTED")
        self.assertEqual(examples["1", "T070"]["price_status"], "NOT_OPENED")
        self.assertIsNone(examples["1", "T070"]["price"])

    def test_previous_next_is_same_control_for_each_budget(self):
        comparisons = self.result["next_comparison"]
        h = [row for row in comparisons if row["model"] == "H"]
        self.assertEqual(len({row["gross_next"] for row in h}), 1)
        self.assertTrue(all(row["next_mark_value"] is None and row["next_cost_bp"] is None for row in h))
        self.assertTrue(all(row["total_cost_delta"] == row["fee_delta"] + row["slippage_delta"] for row in comparisons))

    def test_missing_and_duplicate_source_rows_fail_closed(self):
        with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
            analyze(self.ledger[:-1], self.orders, self.previous)
        with self.assertRaisesRegex(ValueError, "^STOP дубликат"):
            analyze(self.ledger, [self.orders[0], self.orders[0]], self.previous)

    def test_generated_tables_have_contract_and_method_stops(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "output"
            run(ROOT, out)
            with (out / "costs.csv").open(newline="", encoding="utf-8") as file:
                reader = csv.DictReader(file)
                self.assertEqual(tuple(reader.fieldnames or ()), ("model", "budget", *COST_FIELDS))
                self.assertEqual(len(list(reader)), 12)
            summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["market_run"], "STOP")
            self.assertEqual(summary["market_years_completed"], 0)
            self.assertEqual(summary["previous_next_cost_bp"], "UNKNOWN")
