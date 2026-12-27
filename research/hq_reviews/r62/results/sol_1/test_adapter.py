import csv
from decimal import Decimal as D, localcontext
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from adapter import BOOKS, LOG_QUANTUM, PAIRS, ROOT, SCHEMAS, analyze
from fixtures import illustrative_year, write_table


FIXED = ROOT / "research/hq_reviews/r62/fixed"
QUARTER_END = "2020-03-31"


def find_row(rows, **key):
    return next(row for row in rows if all(row[field] == value for field, value in key.items()))


class AdapterTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "books"
        self.schedule, self.tables = illustrative_year(self.folder)
        self.dates = self.schedule.dates

    def snapshot(self, end):
        result = analyze(self.folder, end)
        self.assertEqual((result["status"], result["end"], result["issues"]), ("OK", end, []))
        return result

    def assert_stops_before(self, result, status, day, key):
        previous = self.dates[self.dates.index(day) - 1]
        self.assertEqual((result["status"], result["end"]), (status, previous))
        self.assertIn(key, [item["key"] for item in result["issues"]])
        self.assertEqual({row["date"] for row in result["rows"]["daily"]}, set(self.dates[:self.dates.index(day)]))

    def test_artificial_year_and_late_order(self):
        result = self.snapshot(self.dates[-1])
        self.assertEqual(result["summary"]["transitions"], 252)
        self.assertEqual(len(result["rows"]["daily"]), 759)
        self.assertEqual(len(result["rows"]["windows"]), 36)
        self.assertTrue(all(row["complete"] for row in result["rows"]["windows"]))
        late = find_row(result["rows"]["security_days"], model="H", date=list(self.schedule.first.values())[-1], security_id="Y")
        self.assertEqual((late["position_change"], late["shares_before"], late["fill"], late["shares_after"],
                          late["price_micro"]), ("REDUCE", 2, -1, 1, 20_000))
        json.dumps(result, allow_nan=False)

    def test_full_exit_new_buy_refusal_and_right_before_execution(self):
        swap = list(self.schedule.first.values())[1]
        result = self.snapshot(swap)
        rows = result["rows"]["security_days"]
        old = find_row(rows, model="H", date=swap, security_id="X")
        self.assertEqual((old["position_change"], old["shares_before"], old["shares_after"], old["close_cents"]),
                         ("EXIT", 5, 0, 1_200))
        self.assertEqual((old["price_micro"], old["earned_micro"], old["commission_micro"], old["net_micro"]),
                         (12_500_000, 1_000_000, -18_000, 13_482_000))
        new = find_row(rows, model="H", date=swap, security_id="Y")
        self.assertEqual((new["position_change"], new["price_micro"], new["commission_micro"]), ("OPEN", 0, -3_000))
        denied = find_row(rows, model="H", date=self.dates[1], security_id="Z")
        self.assertEqual((denied["submitted"], denied["fill"], denied["close_cents"], denied["net_micro"]), (1, 0, 100, 0))
        self.assertTrue(any(row["signal"] == list(self.schedule.first)[1] and not row["complete"]
                            for row in result["rows"]["windows"]))

    def test_zero_return_limit_and_payment_excluded(self):
        result = self.snapshot(self.dates[3])
        rows = result["rows"]["daily"]
        zero = find_row(rows, model="H", date=self.dates[2])
        self.assertEqual((zero["price_micro"], zero["earned_micro"], zero["net_micro"]), (-5_000_000, 5_000_000, 0))
        with localcontext() as ctx:
            ctx.prec = 70
            price = D(-5_000_000) * 10_000 / zero["nav_before_micro"]
            self.assertLessEqual(abs(D(zero["price_log_bp"]) - price), LOG_QUANTUM)
            self.assertEqual(D(zero["price_log_bp"]), -D(zero["earned_log_bp"]))
        paid = find_row(rows, model="H", date=self.dates[3])
        self.assertEqual((paid["price_micro"], paid["earned_micro"]), (2_500_000, 0))
        unknown = find_row(result["rows"]["security_days"], model="H", date=self.dates[2], security_id="Z")
        self.assertEqual((unknown["rights_status"], unknown["net_micro"]), ("NO_HOLDING_UNKNOWN_TERMS", 0))

    def test_initial_snapshot_and_middle_of_window(self):
        initial = self.snapshot(self.dates[0])
        self.assertEqual(initial["summary"]["transitions"], 0)
        self.assertFalse(initial["rows"]["windows"])
        self.assertTrue(all(row["start_nav_micro"] == row["start_cash_micro"] == 1_000_000_000
                            and D(row["net_log_bp"]) == 0 for row in initial["rows"]["books"]))
        partial = self.snapshot(self.dates[7])
        self.assertEqual(len(partial["rows"]["windows"]), len(BOOKS))
        self.assertTrue(all(row["end"] == self.dates[7] and not row["complete"] for row in partial["rows"]["windows"]))

    def test_calendar_boundary_and_weekend_cutoff(self):
        friday = "2020-01-03"
        weekend = analyze(self.folder, "2020-01-04")
        self.assertEqual((weekend["status"], weekend["end"]), ("OK", friday))
        self.assertEqual(weekend["rows"], self.snapshot(friday)["rows"])
        for invalid in ("2019-12-30", "2020-12-31", "2020-1-3"):
            result = analyze(self.folder, invalid)
            self.assertEqual((result["status"], result["end"], result["rows"]), ("STOP", None, {}))

    def test_missing_position_cannot_enter_residual(self):
        today = self.dates[2]
        row = find_row(self.tables["positions"], model="H", date=today, security_id="X")
        row["cents"] = "UNKNOWN"
        write_table(self.folder, "positions", self.tables["positions"])
        bad_price = analyze(self.folder, self.dates[3])
        self.assert_stops_before(bad_price, "UNKNOWN", today, f"positions/H/{today}/X/cents")
        self.tables["positions"].remove(row)
        write_table(self.folder, "positions", self.tables["positions"])
        missing = analyze(self.folder, self.dates[3])
        self.assert_stops_before(missing, "UNKNOWN", today, f"positions/H/{today}")

    def test_exit_requires_its_execution_quote(self):
        swap = list(self.schedule.first.values())[1]
        row = find_row(self.tables["orders"], model="B", date=swap, security_id="X")
        row["close_cents"] = ""
        write_table(self.folder, "orders", self.tables["orders"])
        self.assert_stops_before(analyze(self.folder, swap), "UNKNOWN", swap, f"orders/B/{swap}/X/close_cents")

    def test_unpriced_refusal_without_position_has_no_dependent_amount(self):
        today = self.dates[1]
        row = find_row(self.tables["orders"], model="B", date=today, security_id="Z")
        row["close_cents"] = "UNKNOWN"
        write_table(self.folder, "orders", self.tables["orders"])
        detail = find_row(self.snapshot(today)["rows"]["security_days"], model="B", date=today, security_id="Z")
        self.assertEqual((detail["submitted"], detail["fill"], detail["close_cents"], detail["net_micro"]), (1, 0, None, 0))

    def test_conflicting_order_and_close(self):
        today = self.dates[1]
        row = find_row(self.tables["orders"], model="B", date=today, security_id="X")
        row["close_cents"] += 1
        write_table(self.folder, "orders", self.tables["orders"])
        self.assert_stops_before(analyze(self.folder, today), "STOP", today, f"B/{today}/X")

    def test_gap_and_conflicting_key_after_future_row(self):
        today = self.dates[2]
        row = find_row(self.tables["daily"], model="B", date=today)
        self.tables["daily"].append({**row, "nav": row["nav"] - 150_000_000})
        self.tables["daily"].remove(find_row(self.tables["daily"], model="M", date=today))
        write_table(self.folder, "daily", self.tables["daily"])
        result = analyze(self.folder, self.dates[3])
        self.assert_stops_before(result, "STOP", today, f"daily/B/{today}")
        self.assertIn(f"daily/M/{today}", [item["key"] for item in result["issues"]])

    def test_skip_future_amounts_and_keep_valid_out_of_order_keys(self):
        end = self.dates[3]
        baseline = self.snapshot(end)
        for table, rows in self.tables.items():
            first = next(row for row in rows if row["date"] > end)
            future = dict.fromkeys(SCHEMAS[table], "UNREADABLE") | {"date": first["date"]}
            write_table(self.folder, table, [future, *reversed(rows)])
        self.assertEqual(self.snapshot(end), baseline)

    def test_unknown_terms_on_held_issue_stop_the_valuation(self):
        today = self.dates[2]
        row = find_row(self.tables["events"], model="H", date=today, security_id="X", action="EARN")
        row.update(action="NO_HOLDING_UNKNOWN_TERMS", amount_micro="UNKNOWN")
        write_table(self.folder, "events", self.tables["events"])
        self.assert_stops_before(analyze(self.folder, today), "UNKNOWN", today,
                                 f"events/H/{today}/X/{today}/NO_HOLDING_UNKNOWN_TERMS")


class QuarterTests(unittest.TestCase):
    def test_reconciles_every_published_close_and_pair(self):
        result = analyze(FIXED, QUARTER_END)
        self.assertEqual((result["status"], result["end"]), ("OK", QUARTER_END))
        daily = {(row["model"], row["date"]): row for row in result["rows"]["daily"]}
        self.assertEqual(len(daily), 189)
        with (FIXED / "daily.csv").open(newline="", encoding="utf-8") as stream:
            for row in csv.DictReader(stream):
                computed = daily[row["model"], row["date"]]
                self.assertEqual((computed["nav_micro"], computed["price_micro"],
                                  computed["earned_micro"], computed["commission_micro"]),
                                 (int(row["nav"]), int(row["price"]), int(row["earned"]), -int(row["fee"])))
        self.assertEqual(sum(row["submissions"] for row in result["rows"]["books"]), 105)
        self.assertEqual(sum(row["fills"] for row in result["rows"]["books"]), 85)
        self.assertEqual(sum(row["opens"] for row in result["rows"]["books"]), 49)
        self.assertEqual(sum(row["exits"] for row in result["rows"]["books"]), 27)
        books, pairs = result["summary"]["books"], result["summary"]["pairs"]
        for left, right in PAIRS:
            name = f"{left}-{right}"
            row = pairs[name]
            exact = books[left]["end_nav_micro"] - books[right]["end_nav_micro"]
            self.assertEqual(row["net_micro"], exact)
            with localcontext() as ctx:
                ctx.prec = 75
                log = D(10_000) * (D(books[left]["end_nav_micro"]) / books[right]["end_nav_micro"]).ln()
                self.assertLessEqual(abs(D(row["net_log_bp"]) - log), LOG_QUANTUM)
                for table in ("pair_securities", "pair_windows", "pair_days"):
                    values = [item for item in result["rows"][table] if item["pair"] == name]
                    self.assertEqual(sum(item["net_micro"] for item in values), exact)
                    self.assertLessEqual(abs(sum(D(item["net_log_bp"]) for item in values) - log),
                                         (len(values) + 1) * LOG_QUANTUM)

    def test_remove_largest_component_is_fixed_sum_not_new_portfolio(self):
        result = analyze(FIXED, QUARTER_END)
        concentration = result["summary"]["concentration"]
        self.assertEqual(concentration["B-M"]["securities"]["micro"]["top"][0]["remainder"], 243_321_614)
        self.assertTrue(concentration["B-M"]["sessions"]["log_bp"]["all_single_removals_keep_sign"])
        self.assertEqual(concentration["H-M"]["securities"]["log_bp"]["reversed_by"], ["CUSIP.713448108"])
        self.assertEqual(concentration["H-M"]["sessions"]["micro"]["reversed_by"], ["2020-03-20"])


if __name__ == "__main__":
    unittest.main()
