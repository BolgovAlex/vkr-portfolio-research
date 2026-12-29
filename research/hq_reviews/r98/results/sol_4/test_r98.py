"""Авторские проверки точных ценовых границ и сверки архива"""

import csv
import json
import unittest
from fractions import Fraction as F
from math import ceil
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from r98_sol4_inputs import BOOKS, Order, read
from r98_sol4_math import BP, CONTROL_BP, aggregate, cost, price_limit, single_tick
from run import calculate, run

ROOT = Path(__file__).resolve().parents[5]


class ExactTest(unittest.TestCase):
    def test_limit_is_inclusive_and_first_bad_is_the_increment(self):
        for close, limit, q, allowance in ((2800, 2964, 344, 164), (5000, 4850, -7, 150), (1000, 1000, -1, 0)):
            with self.subTest(close=close, limit=limit):
                edge = price_limit(close, limit, q)
                self.assertEqual((edge.last_bp, edge.first_bad_cents), (F(BP * allowance, close), allowance + 1))
                assert edge.last_bp is not None
                self.assertEqual(ceil(F(close, BP) * edge.last_bp), allowance)
                self.assertEqual(ceil(F(close, BP) * (edge.last_bp + F(1, 10**12))), allowance + 1)

    def test_continuous_and_cent_limit_match_when_positive_limit(self):
        prices = ((1001, 1000, -1), (20255, 20387, 45), (6511, 6667, 91))
        for c, lim, q in prices:
            edge = price_limit(c, lim, q)
            assert edge.last_bp is not None
            for b in (F(0), edge.last_bp, edge.last_bp + F(1, 10**9), F(200)):
                d = F(c, BP) * b
                if q > 0:
                    self.assertEqual(c + d <= lim, c + ceil(d) <= lim)
                else:
                    self.assertEqual(c - d >= lim, c - ceil(d) >= lim)

    def test_sale_positivity_and_outside_at_zero(self):
        self.assertEqual(price_limit(10, 0, -1).allowance_cents, 9)
        self.assertEqual(price_limit(10, 0, -1).first_bad_cents, 10)
        before = price_limit(10, 9, 1)
        self.assertIsNone(before.last_bp)
        self.assertEqual(before.first_bad_cents, 0)

    def test_cost_and_fee_side_signs(self):
        buy, sell = cost(2800, 344, 10), cost(2800, -344, 10)
        self.assertEqual((buy.continuous, buy.rounded, buy.tick), (9_632_000, 10_320_000, 688_000))
        self.assertEqual(buy.fee, 3096)
        self.assertEqual(sell.fee, -3096)
        self.assertEqual(buy.total - sell.total, 6192)
        self.assertEqual(cost(2800, 344, 0).total, 0)

    def test_single_total_tick_and_per_share_tick(self):
        parts = [cost(2800, 344, 10), cost(16983, 16, 10)]
        total = aggregate(parts)
        self.assertEqual(total.rounded, 13_040_000)
        self.assertEqual(total.continuous, 12_349_280)
        self.assertEqual(single_tick(total.continuous), 12_350_000)
        self.assertLess(single_tick(total.continuous), total.rounded)

    def test_gap_preserves_submitted_direction_without_fabrication(self):
        row = Order.read({"year": "2019", "signal": "2019-01-31", "execution": "2019-02-01", "month": "2",
                          "security_id": "TEST", "submitted": "-5", "limit_cents": "1234", "status": "UNKNOWN",
                          "filled": "", "price_cents": ""})
        self.assertEqual(row.side, "SELL")
        self.assertIsNone(row.execution)


class PinnedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables, cls.stats = calculate(ROOT)

    def test_all_limits_and_cost_rows(self):
        self.assertEqual(self.stats["status"], "OK")
        limits = self.tables["limits"]
        self.assertEqual(len(limits), 1412)
        self.assertEqual(len({(r["year"], r["model"], r["signal"], r["security_id"]) for r in limits}), 1412)
        self.assertEqual(self.stats["limit_statuses"], {"OK": 1387, "UNKNOWN": 25})
        self.assertTrue(all(not r["last_bp"] and not r["first_bad_cents"] for r in limits if r["status"] == "UNKNOWN"))
        self.assertEqual(max(F(r["last_bp"]) for r in limits if r["status"] == "OK"), F(2390000, 1917))
        self.assertEqual([(r["year"], r["model"], r["bp"]) for r in self.tables["costs"]],
                         [(y, m, bp) for y, m in BOOKS for bp in CONTROL_BP])

    def test_joint_bound_everywhere_earlier_and_2021_b_beyond_grid(self):
        self.assertEqual(len(self.tables["binding_orders"]), 9)
        for row in self.tables["annual_limits"]:
            self.assertGreater(F(row["price_in_range_minus_joint_bp"]), 0)
        row = next(r for r in self.tables["annual_limits"] if (r["year"], r["model"]) == ("2021", "B"))
        self.assertEqual((row["price_constraint"], row["price_last_bp"], row["price_last_in_range_bp"]),
                         ("FULL", "1560000/6511", "200"))
        self.assertEqual(row["joint_last_bp"], "1200/287")

    def test_cash_failure_and_price_failure_dates_distinct(self):
        subset = {r["bp"]: r for r in self.tables["costs"] if (r["year"], r["model"]) == ("2020", "B")}
        ten, hundred = subset[10], subset[100]
        self.assertEqual((ten["conflicts"], ten["first_fail_date"], ten["first_joint_break_date"], ten["scope"]),
                         (0, "", "2020-04-30", "MECHANICAL"))
        self.assertEqual((hundred["conflicts"], hundred["first_fail_date"], hundred["first_joint_break_date"]),
                         (3, "2020-03-02", "2020-01-31"))
        self.assertEqual(hundred["first_joint_break_types"], "RESERVE_FAIL")
        self.assertEqual(hundred["first_fail_keys"].split("|"), ["CUSIP.580135101", "CUSIP.760759100"])

    def test_all_decompositions_reconcile_and_pooled_price_groups(self):
        for r in self.tables["costs"]:
            self.assertEqual(F(r["exact_price_micro"]) + F(r["tick_extra_micro"]), r["rounded_price_micro"])
            self.assertEqual(r["rounded_price_micro"] + r["fee_delta_micro"], r["total_extra_micro"])
            self.assertGreaterEqual(r["one_sum_gap_micro"], 0)
        ten = self.stats["ten_bp_mechanical"]
        self.assertEqual((F(ten["exact_price_micro"]), F(ten["tick_extra_micro"]), ten["fee_delta_micro"]),
                         (6_833_308_910, 385_281_090, 198_795))
        self.assertEqual(ten["conditional_books"], ["2020/H"])
        self.assertEqual(ten["one_sum_gap_per_book_micro"], 385_240_000)
        groups = [r for r in self.tables["price_groups_10bp"] if r["year"] == "POOLED"]
        self.assertEqual([r["recorded"] for r in groups], [0, 160, 605, 622])
        self.assertEqual(groups[0]["rounding_share_q"], "")
        self.assertEqual(groups[0]["contribution_to_total_tick_q"], "")
        self.assertEqual(sum(F(r["contribution_to_total_tick_q"]) for r in groups[1:]), 1)

    def test_pair_has_lower_cents_and_higher_relative_expense(self):
        left, right = self.tables["example_pair"]
        self.assertEqual((left["year"], left["model"], left["execution"]), (right["year"], right["model"], right["execution"]))
        self.assertEqual((left["price_cents"], right["price_cents"]), (2507, 16983))
        self.assertLess(left["added_cents"], right["added_cents"])
        self.assertGreater(F(left["realized_price_bp"]), F(right["realized_price_bp"]))
        self.assertEqual({left["scope"], right["scope"]}, {"MECHANICAL"})

    def test_missing_order_marks_affected_book_only(self):
        def changed(root, name, keys):
            rows = read(root, name, keys)
            if name == "orders":
                rows.pop(next(k for k in rows if k[:2] == ("2019", "H")))
            return rows

        with patch("run.read", side_effect=changed):
            tables, stats = calculate(ROOT)
        broken, independent = tables["annual_limits"][:2]
        self.assertEqual((stats["status"], len(tables["limits"])), ("PARTIAL", 1411))
        self.assertEqual((broken["status"], broken["reason"]), ("UNKNOWN", "MISSING_ORDER_ROWS/1"))
        self.assertEqual(independent["status"], "OK")
        self.assertEqual(len(tables["costs"]), 72)

    def test_prep_fee_conflict_stops_dependent_book(self):
        def changed(root, name, keys):
            rows = read(root, name, keys)
            if name == "packets":
                rows["2019", "H", "1"]["fees_micro"] = "0"
            return rows

        with patch("run.read", side_effect=changed):
            tables, stats = calculate(ROOT)
        self.assertEqual(stats["status"], "PARTIAL")
        self.assertEqual(tables["annual_limits"][0]["status"], "STOP")
        self.assertEqual(tables["annual_limits"][0]["reason"], "NOMINAL_OR_FEE_CONFLICT/1")

    def test_missing_joint_bound_keeps_price_comparison(self):
        def changed(root, name, keys):
            rows = read(root, name, keys)
            if name == "domain":
                rows.pop(("2019", "H"))
            return rows

        with patch("run.read", side_effect=changed):
            tables, stats = calculate(ROOT)
        row = tables["annual_limits"][0]
        self.assertEqual((row["status"], row["joint_status"], row["price_last_bp"]), ("OK", "UNKNOWN", "1117500/5639"))
        self.assertEqual(tables["costs"][0]["scope"], "MECHANICAL")
        self.assertEqual(stats["status"], "PARTIAL")

    def test_inconsistent_joint_bound_never_confers_conditional_status(self):
        def changed(root, name, keys):
            rows = read(root, name, keys)
            if name == "domain":
                rows["2020", "B"]["last_bp"] = "66"
            return rows

        with patch("run.read", side_effect=changed):
            tables, stats = calculate(ROOT)
        broken = next(r for r in tables["annual_limits"] if (r["year"], r["model"]) == ("2020", "B"))
        controls = [r for r in tables["costs"] if (r["year"], r["model"]) == ("2020", "B")]
        self.assertEqual(broken["reason"], "KNOWN_JOINT_BOUND_EXCEEDS_PRICE_BOUND")
        self.assertEqual({r["scope"] for r in controls}, {"MECHANICAL"})
        self.assertEqual(stats["status"], "PARTIAL")

    def test_reproducible_schema_and_no_undefined_numeric_fabrication(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "result"
            run(ROOT, out)
            self.assertEqual(len(list(out.iterdir())), 9)
            with (out / "limits.csv").open(newline="", encoding="utf-8") as file:
                reader = csv.DictReader(file)
                self.assertEqual((reader.fieldnames or [])[:7],
                                 ["year", "model", "signal", "security_id", "status", "last_bp", "first_bad_cents"])
            stats = json.loads((out / "summary.json").read_text())
            self.assertEqual(stats["actual_execution"], "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
