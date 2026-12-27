"""Авторские проверки изоляции дат и арифметики условной продажи."""

import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from adapter import calendar_index, sale_timeline
from static_analysis import (
    HUB,
    NO_DECISION,
    OUTSIDE,
    UNKNOWN,
    access_status,
    close_slice,
    one_share_net,
    read_csv,
    signal_slice,
    window_index,
    write_csv,
    write_static,
)


ROOT = Path(__file__).resolve().parents[5]


class StaticAnalysisTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        hub = ROOT / HUB
        shared = hub / "r82" / "shared"
        cls.calendar = read_csv(shared / "calendar.csv")
        cls.schedule = read_csv(shared / "schedule.csv")
        cls.marks = read_csv(shared / "marks.csv")
        cls.closes = {
            year: read_csv(hub / "r80" / "panel" / f"closes_{year}.csv")
            for year in ("2019", "2021")
        }

    def scope(self, year):
        index = calendar_index(year, [row for row in self.calendar if row["year"] == year])
        return index, window_index(index, self.schedule)

    def test_signal_and_close_invariant_to_dated_file_truncation(self):
        for year, day in (("2019", "2019-11-29"), ("2021", "2021-08-31")):
            with self.subTest(year=year), tempfile.TemporaryDirectory() as temp:
                scope, windows = self.scope(year)
                mark_file = Path(temp) / "marks.csv"
                close_file = Path(temp) / "closes.csv"
                write_csv(mark_file, [row for row in self.marks if row["year"] == year and row["signal"] <= day])
                write_csv(close_file, [row for row in self.closes[year] if row["date"] <= day])
                marks = read_csv(mark_file)
                closes = read_csv(close_file)
                self.assertEqual(
                    signal_slice(scope, windows, self.marks, day), signal_slice(scope, windows, marks, day)
                )
                self.assertEqual(
                    close_slice(scope, windows, self.marks, self.closes[year], day),
                    close_slice(scope, windows, marks, closes, day),
                )

    def test_signal_close_uses_outgoing_composition_and_next_day_uses_new_one(self):
        scope, windows = self.scope("2021")
        day = "2021-08-31"
        before = close_slice(scope, windows, self.marks, self.closes["2021"], day)
        signal = signal_slice(scope, windows, self.marks, day)
        after = close_slice(scope, windows, self.marks, self.closes["2021"], signal["next_session"])
        self.assertEqual(before["signal"], "2021-07-30")
        self.assertEqual(before["next_signal"], day)
        self.assertEqual(after["signal"], day)
        self.assertEqual(after["active"], signal["active"])
        self.assertNotEqual(before["active"], after["active"])
        self.assertTrue(set(before["cumulative"]) <= set(after["cumulative"]))

    def test_unknown_price_and_absent_record_leave_net_blank_and_clock_intact(self):
        scope, windows = self.scope("2021")
        day = "2021-07-01"
        snapshot = close_slice(scope, windows, self.marks, self.closes["2021"], day)
        code = next(code for code in snapshot["active"] if snapshot["quotes"][code]["status"] == "CONDITIONAL")
        filtered = [
            row for row in self.closes["2021"] if (row["date"], row["security_id"]) != (day, code)
        ]
        unavailable = close_slice(scope, windows, self.marks, filtered, day)
        self.assertEqual(unavailable["quotes"][code]["status"], UNKNOWN)
        self.assertEqual(unavailable["quotes"][code]["reason"], "MISSING_ROW")
        self.assertIsNone(unavailable["quotes"][code]["event_rows"])
        self.assertIsNone(one_share_net(unavailable["quotes"][code]["cents"]))
        self.assertEqual(unavailable["next_signal"], snapshot["next_signal"])
        self.assertEqual(access_status(unavailable["next_signal"], sale_timeline(scope, day)["release"]), "YES")
        prior_code = "CUSIP.58933Y105"
        self.assertEqual(snapshot["quotes"][prior_code]["reason"], "ABSENT")
        self.assertEqual(snapshot["quotes"][prior_code]["event_rows"], 0)

    def test_nonpositive_conditional_price_and_duplicate_close_rejected(self):
        scope, windows = self.scope("2019")
        closes = list(self.closes["2019"])
        sample = closes[0]
        with self.assertRaisesRegex(ValueError, "условная цена"):
            close_slice(scope, windows, self.marks, [sample | {"cents": "0"}] + closes[1:], sample["date"])
        with self.assertRaisesRegex(ValueError, "Повторный"):
            close_slice(scope, windows, self.marks, closes + [sample], sample["date"])

    def test_separate_trade_and_settlement_calendars_match_independent_selection(self):
        for year in ("2019", "2021"):
            scope, _ = self.scope(year)
            rows = [row for row in self.calendar if row["year"] == year]
            trading = [row["date"] for row in rows if row["trading"] == "1"]
            for day in trading[1:]:
                settle_after = [row["date"] for row in rows if row["date"] > day and row["settlement"] == "1"]
                expected_settlement = settle_after[1] if len(settle_after) >= 2 else OUTSIDE
                expected_release = next((trade for trade in trading if trade > expected_settlement), OUTSIDE)
                result = sale_timeline(scope, day)
                self.assertEqual(
                    (result["settlement_date"], result["release"]), (expected_settlement, expected_release)
                )
        scope, _ = self.scope("2021")
        self.assertEqual(sale_timeline(scope, "2021-10-07")["release"], "2021-10-13")
        self.assertEqual(sale_timeline(scope, "2021-12-29")["settlement_date"], "2021-12-31")
        self.assertEqual(sale_timeline(scope, "2021-12-29")["release"], OUTSIDE)

    def test_access_priority_and_inclusive_first_opening(self):
        day = "2021-03-31"
        self.assertEqual(access_status(NO_DECISION, OUTSIDE), NO_DECISION)
        self.assertEqual(access_status(NO_DECISION, UNKNOWN), NO_DECISION)
        self.assertEqual(access_status(day, UNKNOWN), UNKNOWN)
        self.assertEqual(access_status(day, OUTSIDE), OUTSIDE)
        self.assertEqual(access_status(day, day), "YES")
        self.assertEqual(access_status(day, "2021-04-01"), "NO")
        self.assertEqual(
            one_share_net(2955), int(Decimal("29.55") * Decimal("0.9997") * Decimal(1_000_000))
        )

    def test_output_scope_and_no_carried_price(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            result = write_static(ROOT, path)
            self.assertEqual(result["files"], {
                "access.csv": 8064, "coverage.csv": 504, "first_close.csv": 24, "gaps.csv": 424,
            })
            starts = result["starts"]
            for year, counts in starts.items():
                with self.subTest(year=year):
                    self.assertEqual(counts["active_close_keys"], 4032)
                    self.assertEqual(counts["unknown_active_mark_keys"], 0)
                    self.assertEqual(counts["unknown_active_first_close_keys"], 0)
                    self.assertEqual(counts["access_inside_year_days"], 249)
                    self.assertEqual(len(counts["settlement_yes_availability_no_dates"]), 11)
                    self.assertEqual(len(counts["different_from_three_trading_days"]), 4)
            self.assertEqual(starts["2019"]["known_net_keys_by_access"]["YES"], 3163)
            self.assertEqual(starts["2021"]["known_net_keys_by_access"]["YES"], 3149)
            self.assertEqual(starts["2019"]["known_net_keys_by_settlement_access"]["YES"], 3339)
            self.assertEqual(starts["2021"]["known_net_keys_by_settlement_access"]["YES"], 3325)
            gaps = read_csv(path / "gaps.csv")
            self.assertEqual(
                len({(row["year"], row["phase"], row["date"], row["security_id"]) for row in gaps}), len(gaps)
            )
            self.assertTrue(all(not row["previous_available"] or row["previous_available"] <= row["date"] for row in gaps))
            same_day = [row for row in gaps if row["previous_available"] == row["date"]]
            self.assertTrue(same_day)
            self.assertTrue(all(row["previous_phase"] == "CLOSE" and row["phase"] == "SIGNAL" for row in same_day))
            rows = read_csv(path / "access.csv")
            self.assertTrue(all(not row["net_micro"] and row["available"] for row in rows if row["price_status"] == UNKNOWN))
            self.assertEqual(result["example"]["close_usd"], "29.55")
            self.assertEqual(result["example"]["net_micro"], 29_541_135)
            self.assertEqual(result["example"]["access_at_settlement"], "YES")
            self.assertEqual(result["example"]["access"], "NO")


if __name__ == "__main__":
    unittest.main()
