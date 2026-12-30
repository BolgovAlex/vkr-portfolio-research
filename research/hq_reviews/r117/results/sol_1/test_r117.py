import csv
import json
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

from api import within
from inputs import Order, _r68, _r70
from limits import geometry, signal_evidence, signal_limit
from run import BASE, TABLES, calculate, verify_inputs, write_result
from study import _exceptions, compare


ROOT = Path(__file__).resolve().parents[5]


def _session(mark="100", **overrides):
    row = dict(
        paths="1", reason="PATH", segment_start="2020-01-02", first_unknown="",
        split="1", after="1", main=mark, cta_first=mark, old_1=mark, old_2="",
    )
    return row | overrides


def _order():
    return Order("R70", 2020, "H", "2020-02-28", "2020-03-02", 1, 2, Fraction(105), None,
                 None, None, "NO_FILL_ROW", "OK")


class LimitTests(unittest.TestCase):
    def test_within_includes_equality_on_both_sides(self):
        limit = Fraction(10)
        for sent, value, expected in (
            (2, "9.99", True), (2, "10.00", True), (2, "10.01", False),
            (-2, "9.99", False), (-2, "10.00", True), (-2, "10.01", True),
        ):
            with self.subTest(sent=sent, price=value):
                self.assertIs(within(sent, limit, Fraction(value)), expected)
        self.assertIsNone(within(2, limit, None))
        self.assertIsNone(within(0, limit, limit))

    def test_invalid_quantity_or_price_stops(self):
        for args in (
            (True, Fraction(10), Fraction(10)), (1, 10.0, Fraction(10)),
            (-1, Fraction(0), Fraction(10)), (1, Fraction(10), Fraction(-1)),
        ):
            with self.subTest(args=args), self.assertRaises(ValueError):
                within(*args)

    def test_touch_and_first_cent_change_are_distinct(self):
        buy = geometry(1, Fraction(100), Fraction(100))
        self.assertEqual((buy["touch_usd"], buy["cent_flip_usd"], buy["cent_flip_bp"]),
                         (0, Fraction("0.01"), 1))
        self.assertFalse(buy["flip_at_touch"])
        sale = geometry(-1, Fraction(100), Fraction("99.50"))
        self.assertEqual((sale["slack_usd"], sale["touch_bp"]), (Fraction("-0.50"), Fraction(10000, 199)))
        self.assertEqual(sale["cent_flip_price"], Fraction(100))
        self.assertTrue(sale["flip_at_touch"])
        self.assertIsNone(geometry(-1, Fraction("0.01"), Fraction("0.01"))["cent_flip_price"])

    def test_signal_support_is_confined_to_signal(self):
        order = _order()
        support = dict(
            qty="2", limit_cents="10500", status="CONDITIONAL", rows="1", reason="OK",
            ordinal="1", mark_cents="10000", compatibility="MATCH",
        )
        outside = _session(paths="0", main="", reason="OUTSIDE")
        known = _session("105.01")
        sessions = {(1, order.signal): outside, (1, order.execution): known}
        row = compare(order, sessions, support)
        self.assertIs(row["signal_match"], True)
        self.assertEqual(row["signal_mark"], Fraction(100))
        self.assertEqual(row["main_close"], Fraction("105.01"))
        self.assertIs(row["main_within"], False)
        self.assertIsNone(row["archive_within"])
        sessions[1, order.execution] = outside
        self.assertIsNone(compare(order, sessions, support)["main_within"])
        with self.assertRaisesRegex(ValueError, "STOP"):
            signal_evidence(order, known, support)
        with self.assertRaisesRegex(ValueError, "другой подаче"):
            signal_evidence(order, outside, support | {"qty": "3"})

    def test_signal_rounding_and_variant_crossing(self):
        mark = Fraction("10.01")
        self.assertEqual(signal_limit(2, mark), Fraction("10.51"))
        self.assertEqual(signal_limit(-2, mark), Fraction("9.51"))
        order = _order()
        sessions = {(1, order.signal): _session(),
                    (1, order.execution): _session("105.00", cta_first="105.01")}
        row = compare(order, sessions, None)
        self.assertIs(row["main_within"], True)
        self.assertIs(row["cta_first_within"], False)
        self.assertTrue(row["observed_switch"])
        facts, _ = _exceptions([row])
        self.assertEqual({r["field"] for r in facts}, {"ARCHIVE_EXECUTION_CLOSE", "S04_EXECUTION_MARK"})
        self.assertIsNone(row["filled"])

    def test_unit_uncertainty_and_missing_lookup(self):
        order = _order()
        start = _session()
        with self.assertRaisesRegex(ValueError, "ключ session"):
            compare(order, {(1, order.signal): start}, None)
        for end in (_session(first_unknown="2020-03-02"), _session(split="2", after="2"),
                    _session(segment_start="2020-03-02")):
            with self.subTest(session=end):
                row = compare(order, {(1, order.signal): start, (1, order.execution): end}, None)
                self.assertEqual(row["main_close"], Fraction(100))
                self.assertIsNone(row["main_within"])
                self.assertFalse(row["observed_switch"])


class JoinTests(unittest.TestCase):
    def setUp(self):
        self.book = dict(year="2020", model="H")
        self.daily = [
            self.book | {"date": dt, "position_count": "0"} for dt in ("2020-02-28", "2020-03-03", "2020-03-06")
        ]
        self.daily.append(dict(year="2020", model="M", date="2020-03-02", position_count="1"))
        self.signals = [self.book | {"signal": "2020-02-28"}]
        self.submission = self.book | dict(date="2020-02-28", ordinal="3", issue="1", field_2="2", field_3="105")
        self.fill = self.book | dict(date="2020-03-03", ordinal="12", issue="1", field_3="2", field_4="105")

    def load_fills(self, *fills):
        return _r70(self.daily, self.signals, [self.submission], fills)

    def test_calendar_and_join_do_not_use_ordinals(self):
        (order,), unused = self.load_fills(self.fill)
        self.assertEqual((order.execution, order.order_ordinal, order.fill_ordinal),
                         ("2020-03-03", 3, 12))
        self.assertEqual((order.filled, order.archive_close, order.fill_status, unused), (2, 105, "FILLED", 0))

    def test_missing_row_keeps_unknown_and_other_book_unlinked(self):
        (order,), unused = self.load_fills(self.fill | {"model": "M", "date": "2020-03-02"})
        self.assertEqual(order.fill_status, "NO_FILL_ROW")
        self.assertIsNone(order.filled)
        self.assertIsNone(order.archive_close)
        self.assertEqual(unused, 1)

    def test_same_issue_duplicate_fill_and_conflicting_quantity(self):
        for fills, reason in (
            ((self.fill, self.fill | {"ordinal": "13"}), "AMBIGUOUS_EXECUTION_KEY"),
            ((self.fill | {"field_3": "-2"},), "FILL_QUANTITY_OR_SIDE_CONFLICT"),
            ((self.fill | {"field_3": "1"},), "FILL_QUANTITY_OR_SIDE_CONFLICT"),
            ((self.fill | {"field_4": "105.01"},), "FILL_LIMIT_CONFLICT"),
            ((self.fill | {"field_4": ""},), "FILL_PRICE_UNKNOWN"),
        ):
            with self.subTest(reason=reason):
                (order,), unused = self.load_fills(*fills)
                self.assertEqual((order.fill_status, order.linkage, unused), ("UNKNOWN", reason, len(fills)))
                self.assertIsNone(order.archive_close)

    def test_calendar_violation_and_duplicate_batch_stop(self):
        self.daily.append(self.book | dict(date="2022-01-03", position_count="0"))
        with self.assertRaisesRegex(ValueError, "дата вне"):
            self.load_fills(self.fill)
        batch = dict(model="H", signal="2020-02-28", execution="2020-03-02", lines="1")
        with self.assertRaisesRegex(ValueError, "повтор ключа"):
            _r68([batch, batch], [])


class PublishedDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables, cls.receipt = calculate(ROOT)

    def test_both_versions_and_all_sides(self):
        versions = self.receipt["versions"]
        r68, r70 = versions["R68"], versions["R70"]
        self.assertEqual((r68["orders"], r68["filled"], r68["saved_zero_fill"], r68["required_exits_filled"]),
                         (431, 409, 22, 90))
        self.assertEqual((r70["orders"], r70["filled"], r70["no_fill_row"], r70["no_fill_row_s04_fail"]),
                         (1412, 1387, 25, 25))
        self.assertEqual((r70["sides"]["BUY"]["no_fill_row"], r70["sides"]["SELL"]["no_fill_row"]), (22, 3))
        self.assertEqual(r70["no_fill_row_keys_with_other_archive_price"], 2)
        self.assertEqual(self.receipt["unlinked_r70_fills"], 0)
        for data in versions.values():
            self.assertEqual((data["signal_rule_match"], data["execution_s04_orders"]),
                             (data["orders"], data["orders"]))
            self.assertEqual(data["archive_matches_s04_price"], data["execution_archive_orders"])
            self.assertEqual((data["observed_switches"], data["archive_s04_switches"]), (0, 0))

    def test_six_support_keys_and_thirteen_unknown_fields(self):
        orders, _, support, exceptions, needs, _ = self.tables
        self.assertEqual((len(orders), len(support), self.receipt["support_keys"]), (1843, 16, 6))
        self.assertTrue(all(r["match"] for r in support))
        self.assertEqual((len(exceptions), len(needs), sum(r["order_references"] for r in needs)), (25, 13, 25))
        self.assertEqual({(r["version"], r["field"]) for r in needs}, {("R70", "ARCHIVE_EXECUTION_CLOSE")})
        self.assertTrue(all(r["archive_within"] is None and r["main_within"] is False for r in exceptions))

    def test_four_archive_minima_and_cent_thresholds(self):
        results = {
            (r["version"], r["side"]): (r["issue"], r["touch_usd"], r["touch_bp"], r["cent_flip_price"])
            for r in self.receipt["nearest"]
            if (r["mode"], r["condition"], r["metric"]) == ("archive", "ALL", "usd")
        }
        self.assertEqual(results, {
            ("R68", "BUY"): (276, Fraction("0.19"), Fraction(23750, 357), Fraction("28.37")),
            ("R68", "SELL"): (260, Fraction("0.80"), Fraction(12500, 93), Fraction("58.71")),
            ("R70", "BUY"): (323, Fraction("0.69"), Fraction(14375, 196), Fraction("94.78")),
            ("R70", "SELL"): (260, Fraction("0.80"), Fraction(12500, 93), Fraction("58.71")),
        })

    def test_output_marks_unknown_and_blank_separately(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder)
            write_result(ROOT, output)
            self.assertEqual({p.name for p in output.iterdir()}, {*TABLES, "summary.json", "section.md"})
            with (output / "limits.csv").open(newline="", encoding="utf-8") as stream:
                row = next(r for r in csv.DictReader(stream) if r["fill_status"] == "NO_FILL_ROW")
                self.assertEqual((row["archive_close"], row["filled"], row["required_exit"]),
                                 ("UNKNOWN", "UNKNOWN", ""))
            result = json.loads((output / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(result["limitations"]["market_run"], "STOP")
            self.assertEqual(result["limitations"]["r70_no_fill_reason"], "UNKNOWN")

    def test_tampered_manifest_stops_before_tables(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / BASE).mkdir(parents=True)
            (root / BASE / "sol_1.sha256").write_text("different manifest\n")
            with self.assertRaisesRegex(ValueError, "STOP: опись"):
                verify_inputs(root)


if __name__ == "__main__":
    unittest.main()
