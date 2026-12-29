import unittest
from dataclasses import replace
from fractions import Fraction
from math import ceil, floor
from pathlib import Path

from analyze_r98 import analyze, analyze_book, check_controls, obstacle
from cash_math import CONTROL_BP, MAX_BP, Prior, adverse_cents, cent_limit, coefficient, event_grid, linear_limit
from r98_archive import Book, Control, Domain, Order, Packet, read_archive


class ExactCashMathTests(unittest.TestCase):
    def test_fee_raises_buy_cost_and_offsets_sell_proceeds_loss(self):
        self.assertEqual(coefficient(2), 20_006)
        self.assertEqual(coefficient(-2), 19_994)
        self.assertEqual(adverse_cents(1_000, 10), 1)
        self.assertEqual(adverse_cents(1_000, 10, right=True), 2)
        self.assertEqual(adverse_cents(1_001, 10, right=True), 2)

    def test_equality_and_simultaneous_jumps(self):
        prior = Prior(((10_000, 10_003), (20_000, 9_997)))
        result = cent_limit(prior, 29_997, event_grid((10_000, 20_000)))
        self.assertEqual((result.status, result.bp, result.slack), ("BOUND", 1, 0))
        self.assertEqual((result.right_slack, result.jump), (-20_000, 20_000))
        self.assertEqual(prior.expense(Fraction(10001, 10000)), 49_997)
        self.assertEqual(linear_limit(prior, 29_997).bp, 1)

    def test_zero_endpoint_and_included_right_edge_of_window(self):
        prior = Prior(((50, 10_003),))
        grid = event_grid((50,))
        at_zero = cent_limit(prior, 0, grid)
        self.assertEqual((at_zero.bp, at_zero.slack, at_zero.right_slack), (0, 0, -10_003))
        at_end = cent_limit(prior, 10_003, grid)
        self.assertEqual((at_end.status, at_end.bp, at_end.slack), ("FULL", MAX_BP, 0))
        self.assertIsNone(at_end.right_slack)
        self.assertEqual(linear_limit(prior, 10_003).status, "FULL")
        self.assertEqual(cent_limit(Prior(()), 0, grid).status, "FULL")

    def test_unknown_settlement_and_known_initial_failure(self):
        prior = Prior(((50, 10_003),), False)
        grid = event_grid((50,))
        self.assertEqual(cent_limit(prior, 1, grid).status, "UNKNOWN")
        self.assertEqual(linear_limit(prior, 1).status, "UNKNOWN")
        self.assertEqual(cent_limit(prior, -1, grid).status, "EMPTY")
        self.assertEqual(linear_limit(prior, -1).status, "EMPTY")

    def test_conflicts_of_both_kinds_on_the_same_date(self):
        day = "2021-01-29"
        first = Packet(2021, "H", 1, "2020-12-31", day, day, 0, 0, 0, "PASS",
                       "NO_RECORDED_SALE", None, ())
        second = Packet(2021, "H", 2, day, "2021-02-01", "2021-02-26", 0, 0, 0, "PASS",
                        "NO_RECORDED_SALE", None, ())
        controls = {
            (1, 25): Control(0, 0, 0, 0, "PASS", 1, "FAIL"),
            (2, 25): Control(0, 0, None, None, "UNKNOWN", 0, "PASS"),
        }
        book = Book(2021, "H", (first, second), controls, Domain("UNKNOWN", None))
        self.assertEqual(obstacle(book, 25), (day, (("CASH_UNKNOWN", 2), ("PRICE_FAIL", 1))))

    def test_settlement_date_must_precede_each_signal_strictly(self):
        sale = Order("2020-12-31", "2021-01-04", "ZZ1", -1, 100, -1, 100)
        first = Packet(2021, "H", 1, "2020-12-31", "2021-01-04", "2021-01-29",
                       1, 1, 0, "PASS", "CLEARED", "2021-01-29", (sale,))
        second = Packet(2021, "H", 2, "2021-01-29", "2021-02-01", "2021-02-26",
                        1, 1, 0, "UNKNOWN", "NO_RECORDED_SALE", None, ())
        third = Packet(2021, "H", 3, "2021-02-26", "2021-03-01", "2021-03-31",
                       1_000_000, 1_000_000, 0, "PASS", "NO_RECORDED_SALE", None, ())
        book = Book(2021, "H", (first, second, third), {}, Domain("UNKNOWN", None))
        statuses = [result.limit.status for result in analyze_book(book)]
        self.assertEqual(statuses, ["FULL", "UNKNOWN", "FULL"])


class ArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[5]
        cls.books, cls.hashes = read_archive(root)
        cls.cash, cls.buffers, cls.annual, cls.omission = analyze(cls.books)

    def test_archive_shape_and_settlement_receipt(self):
        self.assertEqual((len(self.cash), len(self.buffers), len(self.annual), len(self.omission)),
                         (108, 72, 9, 22))
        self.assertEqual(len(self.hashes), 5)
        for book in self.books:
            previous = None
            self.assertEqual(book.packets[0].prior_status, "PASS")
            for packet in book.packets:
                self.assertEqual(packet.cash, packet.day_cash)
                if previous is not None:
                    self.assertTrue(previous.sale_cleared_before(packet.signal))
                    self.assertLess(previous.execution, packet.signal)
                previous = packet
        orders = [order for book in self.books for packet in book.packets for order in packet.orders]
        unknown = [order for order in orders if order.filled is None]
        self.assertEqual(len(unknown), 25)
        self.assertTrue(all(order.price_cents is None for order in unknown))
        self.assertEqual(sum(order.qty < 0 for order in unknown), 3)

    def test_all_endpoints_from_earlier_order_rows(self):
        table = {(row["year"], row["model"], row["month"]): row for row in self.cash}
        for book in self.books:
            fills = []
            for packet in book.packets:
                row = table[book.year, book.model, packet.month]
                with self.subTest(year=book.year, model=book.model, month=packet.month):
                    budget = packet.cash - packet.reserve
                    bp = row["last_bp"]
                    price_load = [
                        (Fraction(o.price_cents, 10_000),
                         (10_003 * o.filled if o.filled > 0 else -9_997 * o.filled))
                        for o in fills
                    ]
                    at = budget - sum(ceil(bp * price) * weight for price, weight in price_load)
                    self.assertEqual(at, row["slack_at_bp_micro"])
                    self.assertGreaterEqual(at, 0)
                    if row["status"] == "BOUND":
                        right = budget - sum((floor(bp * price) + 1) * weight
                                             for price, weight in price_load)
                        self.assertEqual(right, row["slack_right_micro"])
                        self.assertLess(right, 0)
                    else:
                        self.assertEqual(bp, 200)
                        self.assertIsNone(row["slack_right_micro"])
                    slope = sum((price * weight for price, weight in price_load), Fraction(0))
                    expected = min(200, budget / slope) if slope else 200
                    self.assertEqual(row["continuous_bp"], expected)
                fills.extend(packet.fills)

    def test_all_control_reserves_minimal_and_dates_separate(self):
        rows = {(row["year"], row["model"], row["bp"]): row for row in self.buffers}
        for book in self.books:
            for bp in CONTROL_BP:
                row = rows[book.year, book.model, bp]
                slacks = [book.controls[p.month, bp].slack for p in book.packets]
                buffer = row["buffer_micro"]
                self.assertEqual(buffer, max(0, -min(slacks)))
                self.assertTrue(all(buffer + slack >= 0 for slack in slacks))
                if buffer > 0:
                    self.assertTrue(any(buffer - 1 + slack < 0 for slack in slacks))
                expected_first = next((p.signal for p, slack in zip(book.packets, slacks)
                                       if slack < 0), None)
                self.assertEqual(row["first_fail_signal"], expected_first)
                self.assertGreaterEqual(row["rounding_buffer_micro"], 0)

        price_first = rows[2021, "M", 200]
        self.assertEqual(
            (price_first["first_joint_stop_date"], price_first["first_fail_signal"],
             price_first["first_joint_stop_reasons"], price_first["first_fail_stage_book"]),
            ("2021-01-04", "2021-01-29", "PRICE_FAIL:1", "AFTER_FIRST_STOP"),
        )
        report = rows[2020, "B", 10]
        self.assertEqual(
            (report["first_fail_signal"], report["binding_signal"], report["buffer_micro"],
             report["rounding_buffer_micro"], report["buffer_bp_of_start"]),
            ("2020-04-30", "2020-11-30", 547_403_419, Fraction(20_405_423_681, 500),
             Fraction(547_403_419, 10_000_000)),
        )
        clear = rows[2020, "H", 10]
        self.assertEqual(clear["buffer_micro"], 0)
        self.assertIsNone(clear["first_fail_signal"])

    def test_tied_jump_and_unrecorded_purchase_witness(self):
        row = next(r for r in self.cash if r["jumping_price_count"] == 2)
        self.assertEqual(
            (row["signal"], row["last_bp"], row["slack_at_bp_micro"], row["slack_right_micro"]),
            ("2019-03-29", Fraction(5_000, 31), 2_429_307, -100_642),
        )
        affected = [r for r in self.cash if r["unknown_buy_orders"]]
        self.assertEqual(len(affected), 5)
        self.assertEqual(sum(r["discrete_boundary_changed"] for r in affected), 4)
        self.assertEqual(sum(r["continuous_boundary_changed"] for r in affected), 4)
        witness = next(r for r in affected if (r["year"], r["model"]) == (2020, "B"))
        self.assertEqual(witness["omitted_reserve_micro"], 41_470_497_418)
        self.assertEqual(witness["last_bp"], Fraction(230_000, 8_511))
        self.assertEqual(witness["last_bp_without_unknown_buys"], 200)
        for row in self.annual:
            self.assertEqual(row["last_bp"], row["last_bp_without_unknown_buys"])
            self.assertEqual(row["continuous_bp"], row["continuous_bp_without_unknown_buys"])
        for row in self.buffers:
            self.assertEqual(row["buffer_micro"], row["buffer_without_unknown_buys_micro"])
            self.assertEqual(row["continuous_buffer_micro"], row["continuous_buffer_without_unknown_buys_micro"])

    def test_control_mismatch_is_rejected(self):
        book = self.books[0]
        controls = dict(book.controls)
        controls[1, 10] = replace(controls[1, 10], prior=1)
        with self.assertRaisesRegex(ValueError, "Денежный контроль 2019/H/1"):
            check_controls(replace(book, controls=controls), analyze_book(book))


if __name__ == "__main__":
    unittest.main()
