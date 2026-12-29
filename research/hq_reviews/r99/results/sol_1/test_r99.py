import unittest
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

from analysis_r99 import analyze, neighbor, pareto_choice
from archive import Book, Order, Packet, read_archive
from depth import Check, check_book, check_group, depth_check, first_diagonal
from run import make_summary


def order(q, cents, limit, key="ZZ1", execution="2021-01-04"):
    return Order("2020-12-31", execution, key, q, limit, q, cents, "RECORDED")


def first_packet(orders=(), cash=1_000_000_000, reserve=0):
    return Packet(1, "2020-12-31", "2021-01-04", "2021-01-29", cash, reserve, "PASS",
                  "NO_RECORDED_SALE", None, tuple(orders))


class DepthTests(unittest.TestCase):
    def test_partial_last_level_and_boundary_included(self):
        for q, limit, expected in ((5, 10_005, 80_024), (-5, 9_997, 79_976)):
            level = depth_check(order(q, 10_001, limit), 201)
            self.assertEqual((level.capacity, level.step, level.last_index), (2, 2, 2))
            self.assertEqual((level.last_price, level.expense, level.issues), (limit, expected, ()))
            blocked = depth_check(order(q, 10_001, limit), 200)
            self.assertIn("LIMIT_BUY" if q > 0 else "LIMIT_SELL", blocked.issues)
            self.assertIsNone(blocked.expense)

    def test_zero_capacity_has_no_last_price_or_expense(self):
        level = depth_check(order(-1, 287_891, 280_000), 2_878)
        self.assertEqual(level.issues, ("ZERO_LEVEL_CAPACITY",))
        self.assertEqual(level.capacity, 0)
        self.assertIsNone(level.last_price)
        self.assertIsNone(level.expense)

    def test_nonpositive_last_price_and_limit_are_both_preserved(self):
        level = depth_check(order(-101, 2, 1), 1)
        self.assertEqual((level.capacity, level.last_price), (50, 0))
        self.assertEqual(level.issues, ("POSITIVE_PRICE", "LIMIT_SELL"))
        self.assertIsNone(level.expense)

    def test_expense_matches_step_by_step_and_decreases(self):
        for q in (-11, -5, 5, 11):
            sign = 1 if q > 0 else -1
            base = order(q, 10_001, 50_000 if q > 0 else 1)
            previous = None
            for d in (101, 201, 301, 501, 1_101):
                level = depth_check(base, d)
                indices = [i // level.capacity for i in range(abs(q))]
                expected = sum(indices) * 2 * (10_000 + 3 * sign)
                self.assertEqual(level.expense, expected)
                if previous is not None:
                    self.assertLessEqual(expected, previous)
                previous = expected

    def test_blank_recorded_price_is_unknown_at_execution(self):
        source = {
            "signal": "2020-12-31", "execution": "2021-01-04", "security_id": "ZZ1",
            "submitted": "4", "limit_cents": "1010", "filled": "4", "price_cents": "",
            "status": "RECORDED",
        }
        missing = Order.from_row(source)
        result = check_book(Book(2021, "H", (first_packet([missing]),)), 100, 100)
        self.assertEqual((result.status, result.date), ("UNKNOWN", "2021-01-04"))
        issue = result.issues[0]
        self.assertEqual((issue.kind, issue.order.security_id), ("ORDER_FIELD_UNKNOWN", "ZZ1"))
        self.assertIsNone(issue.level.expense)
        self.assertIsNone(issue.margin())

    def test_unrecorded_order_is_outside_covered_execution_but_its_reserve_stays(self):
        unknown = Order("2020-12-31", "2021-01-04", "ZZ2", 4, 1_010, None, None, "UNKNOWN")
        full_reserve = 4 * 1_010 * 10_003
        packet = first_packet([unknown], cash=full_reserve, reserve=full_reserve)
        result = check_book(Book(2021, "M", (packet,)), 0, 0)
        self.assertEqual(result.status, "PASS")
        self.assertEqual(result.cash["M", 1].slack, 0)
        reserve_fail = check_book(Book(2021, "M", (replace(packet, cash=full_reserve-1),)), 0, 0)
        self.assertEqual(reserve_fail.issues[0].margin(), -1)

    def test_cash_on_next_signal_uses_only_preceding_expense(self):
        prior = order(5, 10_001, 10_005)
        first = first_packet([prior])
        current = Order("2021-01-29", "2021-02-01", "ZZ2", -5, 9_990, -5, 10_001, "RECORDED")
        later = Packet(2, "2021-01-29", "2021-02-01", "2021-02-26", 90_000, 10_000,
                       "PASS", "CLEARED", "2021-02-03", (current,))
        book = Book(2021, "B", (first, later))
        result = check_book(book, 201, 201)
        self.assertEqual((result.date, result.status), ("2021-01-29", "FAIL"))
        issue = result.issues[0]
        self.assertEqual((issue.kind, issue.cash.prior_buy, issue.cash.prior_sell, issue.margin()),
                         ("RESERVE", 80_024, 0, -24))
        lo, below = first_diagonal(book, 1000)
        self.assertEqual((lo, below.status), (301, "FAIL"))

    def test_missing_settlement_date_does_not_authorize_cash(self):
        sale = order(-3, 10_001, 9_990)
        first = replace(first_packet([sale]), sale_status="CLEARED", first_zero=None)
        next_packet = Packet(2, "2021-01-29", "2021-02-01", "2021-02-26", 100, 0,
                             "PASS", "NO_RECORDED_SALE", None, ())
        result = check_book(Book(2021, "B", (first, next_packet)), 1000, 1000)
        self.assertEqual((result.status, result.date), ("UNKNOWN", "2021-01-29"))
        self.assertEqual(result.issues[0].kind, "PRIOR_SETTLEMENT_UNKNOWN")
        self.assertIsNone(result.issues[0].cash.prior_sell)
        self.assertIsNone(result.issues[0].margin())

    def test_preserves_all_simultaneous_causes_including_a_blank_reserve(self):
        bad_prices = [order(5, 10_001, 10_005, key) for key in ("ZZ1", "ZZ2")]
        h = Book(2021, "H", (first_packet(bad_prices),))
        b_packet = replace(first_packet(reserve=None), signal="2021-01-04", execution="2021-01-05")
        b = Book(2021, "B", (b_packet,))
        result = check_group([h, b], 101, 101)
        self.assertEqual((result.date, result.status), ("2021-01-04", "FAIL"))
        self.assertEqual(
            [(i.model, i.phase, i.kind) for i in result.issues],
            [("H", "EXECUTION", "LIMIT_BUY"), ("H", "EXECUTION", "LIMIT_BUY"),
             ("B", "SIGNAL", "SIGNAL_VALUE_UNKNOWN")],
        )
        self.assertIsNone(result.issues[-1].margin())

    def test_selection_preserves_all_minimizers_and_outside_neighbor(self):
        pairs = [(2, 8), (3, 5), (5, 3), (7, 1), (8, 0)]
        self.assertEqual(pareto_choice(pairs), (5, [(3, 5), (5, 3), (7, 1), (8, 0)]))
        result = neighbor([], 2021, 0, 3, "LEFT", -1, 3, Check((), {}))
        self.assertEqual(result, ("OUTSIDE", "OUTSIDE", []))


class ArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[5]
        books, front, points, conflicts, hashes = read_archive(root)
        cls.out = analyze(books, front, points, conflicts)
        cls.summary = make_summary(books, hashes, cls.out, conflicts)

    def test_selection_exact_per_year_and_per_book(self):
        observed = [
            (r["year"], r["equal_usd"], r["opt_x"], r["opt_y"], r["saving_usd"],
             r["saving_pct_of_equal"], r["limiting_books"], r["optimal_pairs"])
            for r in self.out["choice"]
        ]
        self.assertEqual(observed, [
            (2019, 2351, 2776, 1463, 463, Fraction(23_150, 2351), "M", 1),
            (2020, 2879, 1908, 2879, 971, Fraction(48_550, 2879), "H|B|M", 1),
            (2021, 1128, 1159, 1055, 42, Fraction(175, 94), "B", 1),
        ])
        self.assertEqual([r["equal_usd"] for r in self.out["books"]],
                         [837, 1256, 2351, 2879, 2879, 2879, 678, 1128, 994])
        self.assertTrue(all(not r["points_mismatches"] for r in self.out["choice"]))

    def test_all_frontier_pairs_and_neighbors(self):
        self.assertEqual(len(self.out["front"]), 682)
        for row in self.out["front"]:
            self.assertEqual((row["status"], row["left_status"], row["down_status"]),
                             ("PASS", "FAIL", "FAIL"))
            self.assertEqual(row["sum_usd"], row["x"] + row["y"])
            self.assertTrue(row["left_fail"])
            self.assertTrue(row["down_fail"])
        self.assertEqual(len(self.out["constraints"]), 1373)
        for row in self.out["constraints"]:
            self.assertGreaterEqual(row["edge_margin"], 0)
            self.assertLess(row["tested_margin"], 0)
            self.assertEqual(row["deficit"], -row["tested_margin"])
        self.assertEqual(self.summary["counts"]["unknown"], 25)
        self.assertEqual(self.summary["counts"]["unknown_buys"], 22)
        self.assertEqual(self.summary["price_base_conflicts"], {})

    def test_2020_all_alternatives_stop_at_the_same_execution(self):
        causes = [row for row in self.out["constraints"]
                  if row["year"] == 2020 and row["move"] == "EQUAL_BELOW"]
        self.assertEqual({row["model"] for row in causes}, {"H", "B", "M"})
        for row in causes:
            self.assertEqual((row["date"], row["phase"], row["security_id"], row["deficit"]),
                             ("2020-07-01", "EXECUTION", "CUSIP.023135106", 1))

    def test_jump_explained_by_preceding_purchases(self):
        example = self.out["jump_example"]
        edge, cash, changes = example["edge"], example["cash"], example["buy_changes"]
        self.assertEqual((edge["x_prev"], edge["y_prev"], edge["x"], edge["y"], edge["sell_per_buy"]),
                         (659, 6156, 660, 5039, 1117))
        self.assertEqual((cash["date"], cash["model"], cash["tested_margin"], cash["edge_margin"]),
                         ("2021-11-30", "B", -7_864_728, 37_642))
        self.assertEqual(cash["edge_prior_sell_micro"], cash["tested_prior_sell_micro"])
        self.assertEqual([r["expense_drop_micro"] for r in changes], [7_282_184, 620_186])


if __name__ == "__main__":
    unittest.main()
