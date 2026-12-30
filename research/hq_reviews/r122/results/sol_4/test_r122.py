import csv
import sys
import unittest
from copy import deepcopy
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import executions, value
from run import CYCLE, _books, _order_rows, _prefix, run

ROOT = Path(__file__).resolve().parents[5]
SIGNAL = "2020-02-28"
EXECUTION = "2020-03-02"
LATER = "2020-03-03"


def state(day, **fields):
    return {"year": "2020", "model": "H", "date": day} | fields


def order(**fields):
    return state(SIGNAL, issue="407", qty="5", limit="10.10", ordinal="1") | fields


def fill(**fields):
    return state(EXECUTION, issue="407", qty="3", price="10.10", fee="0.00909", ordinal="9") | fields


def mark(main, day=EXECUTION, issue="407"):
    return {"date": day, "issue": issue, "main": main}


class ExecutionTests(unittest.TestCase):
    def setUp(self):
        self.calendar = [state(SIGNAL), state(EXECUTION), state(LATER)]
        self.packets = [state(SIGNAL, lines="1")]

    def test_partial_buy_at_limit_and_different_mark(self):
        args = (self.calendar, [order()], [fill()], self.packets, [mark("11.00")])
        before = deepcopy(args)
        row, = executions(*args)
        self.assertEqual(row, state(
            SIGNAL, issue="407", execution=EXECUTION, qty=3, price=Fraction(101, 10),
            fee=Fraction(909, 100000), status="RECORDED", mark_match=False,
        ))
        self.assertEqual(tuple(row), ("year", "model", "date", "issue", "execution", "qty", "price", "fee", "status", "mark_match"))
        self.assertEqual(args, before)

    def test_partial_sale_at_limit_books_fee_once(self):
        orders = [order(qty="-5", limit="12")]
        fills = [fill(qty="-2", price="12", fee="0.0072")]
        accepted = executions(self.calendar, orders, fills, self.packets, [mark("12")])
        self.assertEqual((accepted[0]["qty"], accepted[0]["mark_match"]), (-2, True))
        checked, = _order_rows(accepted, orders, {(EXECUTION, "407"): Fraction(12)})
        self.assertEqual(checked["fill_gap_bp_of_limit"], 0)
        self.assertEqual(checked["fill_gap_less_fee_usd"], Fraction(-72, 10_000))
        self.assertEqual(checked["fill_gap_less_fee_bp_of_limit"], -3)
        self.assertEqual(checked["trade_cash_usd"], Fraction(239_928, 10_000))

    def test_pending_then_no_record_does_not_infer_execution(self):
        orders = [order()]
        pending, = executions(self.calendar[:1], orders, [], self.packets, [mark("9", day=SIGNAL)])
        self.assertEqual((pending["status"], pending["execution"]), ("PENDING", None))
        missing, = executions(self.calendar[:2], orders, [], self.packets, [mark("9")])
        self.assertEqual((missing["status"], missing["execution"]), ("NO_RECORD", EXECUTION))
        for result in (pending, missing):
            self.assertTrue(all(result[field] is None for field in ("qty", "price", "fee", "mark_match")))
        checked, = _order_rows([missing], orders, {(EXECUTION, "407"): Fraction(9)})
        self.assertGreater(checked["main_gap_bp_of_limit"], 0)
        self.assertEqual(checked["main_gap_usd_on_order_qty"], Fraction(11, 2))
        self.assertIsNone(checked["trade_cash_usd"])

    def test_missing_mark_does_not_reject_execution(self):
        for marks in ([], [mark("UNKNOWN")], [mark("10.10", day=SIGNAL)]):
            with self.subTest(marks=marks):
                row, = executions(self.calendar, [order()], [fill()], self.packets, marks)
                self.assertEqual((row["status"], row["price"], row["mark_match"]), ("RECORDED", Fraction(101, 10), None))

    def test_invalid_fills(self):
        for change, message in (
            ({"qty": "0"}, "fills.qty"), ({"qty": "-3"}, "fills.qty"), ({"qty": "6"}, "fills.qty"),
            ({"price": "0"}, "fills.price"), ({"price": "UNKNOWN"}, "fills.price"),
            ({"price": "10.11", "fee": "0.009099"}, "fills.price"), ({"fee": "0.00908"}, "fills.fee"),
            ({"date": LATER}, "строго следующую сессию"), ({"date": SIGNAL}, "строго следующую сессию"),
            ({"year": "2019"}, "fills: чужая книга"), ({"model": "B"}, "fills: чужая книга"),
        ):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, message):
                executions(self.calendar, [order()], [fill(**change)], self.packets, [])
        with self.assertRaisesRegex(ValueError, "fills.price"):
            executions(self.calendar, [order(qty="-5")], [fill(qty="-3", price="10.09")], self.packets, [])

    def test_conflicts_in_keys_and_packets(self):
        invalid = (
            (self.calendar, [order(), order()], [], self.packets, [], "orders: повторный ключ"),
            (self.calendar, [order()], [fill(), fill()], self.packets, [], "fills: повторный ключ"),
            (self.calendar, [order()], [fill(issue="999")], self.packets, [], "fills: повторный ключ или нет подачи"),
            (self.calendar, [order()], [fill()], [state(SIGNAL, lines="2")], [], "packets.lines"),
            (self.calendar, [order()], [fill()], [], [], "отсутствует пакет"),
            (self.calendar, [order()], [fill()], self.packets * 2, [], "packets: повторная дата"),
            (self.calendar, [order()], [fill()], self.packets, [mark("12"), mark("13")], "marks: чужая дата или повторный ключ"),
            (self.calendar[:1], [order()], [], self.packets, [mark("12")], "marks: чужая дата"),
            (self.calendar + [state(LATER)], [order()], [], self.packets, [], "calendar: повторная дата"),
        )
        for calendar, orders, fills, packets, marks, message in invalid:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                executions(calendar, orders, fills, packets, marks)


class ValuationTests(unittest.TestCase):
    def test_missing_quantity_and_mark_are_local_and_same_day_only(self):
        calendar = [state(SIGNAL), state(EXECUTION)]
        inventory = [
            state(SIGNAL, positions={}),
            state(EXECUTION, positions={"407": 2, "3": None, "245": 1, "other": 0}),
        ]
        marks = [mark("10.11"), mark("4", issue="3"), mark("12", day=SIGNAL, issue="245")]
        before = deepcopy((calendar, inventory, marks))
        result = value(calendar, inventory, marks)
        self.assertEqual(result, [
            state(SIGNAL, values={}, stocks=Fraction(0)),
            state(EXECUTION, values={"407": Fraction(1011, 50), "3": None, "245": None, "other": Fraction(0)}, stocks=None),
        ])
        self.assertEqual((calendar, inventory, marks), before)

    def test_repricing_after_close_and_sale_to_zero(self):
        actual = value(
            [state(SIGNAL), state(EXECUTION), state(LATER)],
            [state(SIGNAL, positions={}), state(EXECUTION, positions={"407": 2}), state(LATER, positions={})],
            [mark("10.11")],
        )
        self.assertEqual([row["stocks"] for row in actual], [Fraction(0), Fraction(1011, 50), Fraction(0)])

    def test_conflicting_inventory_and_invalid_price(self):
        for inventory, marks, message in (
            ([], [], "inventory: отсутствует состояние"),
            ([state(EXECUTION, positions={}, model="B")], [], "inventory: чужая книга"),
            ([state(EXECUTION, positions={"407": -1})], [], "inventory.positions"),
            ([state(EXECUTION, positions={"407": True})], [], "inventory.positions"),
            ([state(EXECUTION, positions={"407": 1})], [mark("0")], "marks.main"),
            ([state(EXECUTION, positions={})] * 2, [], "inventory: повторная дата"),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                value([state(EXECUTION)], inventory, marks)


class ArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.out = Path(cls.temp.name) / "result"
        cls.summary = run(ROOT, cls.out)

    def test_all_nine_books_and_all_archived_records(self):
        summary = self.summary
        self.assertEqual((summary["orders"], summary["recorded"], summary["no_record"], summary["pending"]),
                         (1412, 1387, 25, 0))
        self.assertEqual((summary["mark_matches"], summary["no_record_adverse_mark"]), (1387, 25))
        self.assertEqual((summary["calendar_rows"], summary["position_rows"]), (2280, 23211))
        self.assertEqual({(r["year"], r["model"]) for r in summary["books"]},
                         {(year, model) for year in ("2019", "2020", "2021") for model in ("H", "B", "M")})
        self.assertTrue(all(row["unknown_daily_stock_values"] == 0 for row in summary["books"]))
        with (self.out / "orders_checked.csv").open(newline="", encoding="utf-8") as stream:
            orders = list(csv.DictReader(stream))
        absent = [row for row in orders if row["status"] == "NO_RECORD"]
        self.assertEqual(len(absent), 25)
        self.assertTrue(all(row["qty"] == row["price"] == row["fee"] == "UNKNOWN" for row in absent))

    def test_two_real_signal_boundaries_and_daily_marks(self):
        rows = self.summary["asof_examples"]
        for pending, unrecorded, issue, mark_price, gap_bp, gap_usd, stocks in (
            (rows[0], rows[1], "407", Fraction(16746, 100), Fraction(-285000, 1367), Fraction(-5643, 50), Fraction(3919993, 50)),
            (rows[2], rows[3], "3", Fraction(3718, 100), Fraction(-100000, 1849), Fraction(-224, 5), Fraction(4088093, 100)),
        ):
            with self.subTest(issue=issue):
                self.assertEqual((pending["status"], pending["execution_main_usd"]), ("PENDING", None))
                self.assertEqual((unrecorded["status"], unrecorded["issue"]), ("NO_RECORD", issue))
                self.assertEqual(unrecorded["execution_main_usd"], mark_price)
                self.assertEqual(unrecorded["main_gap_bp_of_limit"], gap_bp)
                self.assertEqual(unrecorded["main_gap_usd_on_order_qty"], gap_usd)
                self.assertEqual((unrecorded["fixture_qty"], unrecorded["fixture_stocks_usd"]), (0, stocks))
        bought, held = rows[4:]
        self.assertEqual((bought["fixture_prior_qty"], bought["fixture_qty"], held["fixture_qty"]), (0, 9, 9))
        self.assertEqual(bought["trade_cash_usd"], Fraction(-1_823_496_885, 1_000_000))
        self.assertEqual(held["fixture_value_usd"] - bought["fixture_value_usd"], Fraction(-684, 25))

    def test_archive_prefix_contains_no_future_rows(self):
        book = _books(ROOT / CYCLE / "shared")["2020", "H"]
        prefix = _prefix(book, SIGNAL)
        self.assertTrue(all(row["date"] <= SIGNAL for rows in prefix.values() for row in rows))
        self.assertTrue(any(row["issue"] == "3" and row["date"] == SIGNAL for row in prefix["orders"]))
        self.assertTrue(any(row["date"] == EXECUTION for row in book["fills"]))
        self.assertFalse(any(row["date"] == EXECUTION for row in prefix["fills"]))

    def test_tightest_basis_points_are_exact_on_both_sides(self):
        rows = [r for r in self.summary["tight_cases"] if r["criterion"] == "fill_gap_bp_of_limit"]
        for side, expected in (("BUY", Fraction(1_320_000, 20_387)), ("SELL", Fraction(1_080_000, 15_709))):
            sides = [r for r in rows if r["side"] == side]
            self.assertEqual({r["model"] for r in sides}, {"H", "B", "M"})
            self.assertTrue(all(r["issue"] == "245" and r["fill_gap_bp_of_limit"] == expected for r in sides))
            self.assertTrue(all(r["fill_gap_usd_on_filled_qty"] - r["fee"] == r["fill_gap_less_fee_usd"] for r in sides))


if __name__ == "__main__":
    unittest.main()
