"""Авторские проверки покрытия, границ владения и трех денежных стадий."""

from fractions import Fraction
import importlib.util
from pathlib import Path
import sys
import unittest


def load_runner():
    spec = importlib.util.spec_from_file_location("r80_sol3_runner", Path(__file__).with_name("run.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


run = load_runner()
ROOT = Path(__file__).resolve().parents[5]


class GivenRows:
    def __init__(self, by_path):
        self.by_path = by_path

    def rows(self, path):
        return iter(self.by_path.get(path, ()))


def short_calendar():
    trading = ("2020-12-24", "2020-12-28", "2020-12-30")
    days = {
        f"2020-12-{day}": (day in (24, 28, 30), day in (24, 30), False)
        for day in range(24, 31)
    }
    assigned = {day: "2020-11-30" for day in trading}
    return run.Calendar(days, trading, ("2020-11-30",), assigned)


def synthetic_event(**edits):
    return {
        "year": "2020", "signal": "2020-11-30", "date": "2020-12-24", "security_id": "SYNTHETIC_01",
        "trading": "1", "kind": "dividends", "rows": "1", "status": "CONDITIONAL",
        "cash_usd": "0.5", "ratio": "", "scheduled": "2020-12-25", **edits,
    }


class CalendarAndCoverage(unittest.TestCase):
    def test_nontrading_due_uses_trading_rather_than_settlement(self):
        pay_status, pay, open_status, opened, shifted = run.plan_close(
            short_calendar(), "2020-12-24", "2020-12-25", "synthetic",
        )
        self.assertEqual((pay_status, pay, open_status, opened, shifted), (
            "CONDITIONAL", "2020-12-28", "CONDITIONAL", "2020-12-30", True,
        ))

    def test_same_day_close_does_not_fund_same_day_purchase(self):
        event = run.event_record(synthetic_event(scheduled="2020-12-24"), short_calendar(), "synthetic")
        self.assertEqual(run.cash_stages([event], "2020-12-24"), (Fraction(1, 2), Fraction(1, 2), 0))
        self.assertEqual(run.cash_stages([event], "2020-12-28"), (Fraction(1, 2), Fraction(1, 2), Fraction(1, 2)))

    def test_outside_plan_and_last_session_opening_stay_inside_own_start(self):
        event = run.event_record(synthetic_event(scheduled="2020-12-30"), short_calendar(), "synthetic")
        self.assertEqual((event["plan_close"], event["available_status"], event["available_open"]), ("2020-12-30", "OUTSIDE", None))
        self.assertEqual(run.cash_stages([event], "2020-12-30"), (Fraction(1, 2), Fraction(1, 2), 0))
        outside = run.event_record(synthetic_event(scheduled="OUTSIDE"), short_calendar(), "synthetic")
        self.assertEqual((outside["plan_close_status"], outside["available_status"]), ("OUTSIDE", "OUTSIDE"))
        self.assertEqual(run.cash_stages([outside], "2020-12-30"), (Fraction(1, 2), 0, 0))

    def test_zero_rate_unknown_rate_and_unknown_due_are_separate(self):
        calendar = short_calendar()
        zero = run.event_record(synthetic_event(cash_usd="0"), calendar, "zero")
        self.assertEqual(zero["event_class"], "ZERO_RATE")
        self.assertEqual(run.cash_stages([zero], "2020-12-30"), (0, 0, 0))
        self.assertEqual(run.cash_stages([], "2020-12-30"), (0, 0, 0))
        missing_rate = run.event_record(synthetic_event(cash_usd="", scheduled="", status="STOP"), calendar, "rate")
        self.assertEqual(missing_rate["event_class"], "UNKNOWN_RATE")
        self.assertEqual(run.cash_stages([zero, missing_rate], "2020-12-30"), (None, None, None))
        missing_due = run.event_record(synthetic_event(scheduled=""), calendar, "schedule")
        self.assertEqual(run.cash_stages([missing_due], "2020-12-30"), (Fraction(1, 2), None, None))

    def test_quantity_change_blocks_static_cash_for_one_share(self):
        item = run.event_record(synthetic_event(kind="splits", status="STOP", cash_usd="", scheduled=""), short_calendar(), "split")
        self.assertEqual(item["event_class"], "QUANTITY_CHANGE")
        self.assertEqual(run.cash_stages([item], "2020-12-30"), (None, None, None))

    def test_duplicate_event_key_stops_even_with_matching_count(self):
        row = synthetic_event()
        key = row["year"], row["date"], row["security_id"]
        expected = {key: (row["signal"], 1)}
        closes = {key: run.Close(100, "CONDITIONAL", "OK", 2)}
        with self.assertRaisesRegex(run.SourceStop, "DUPLICATE_KEY") as exc:
            run.read_events(GivenRows({run.EVENTS: [row, dict(row)]}), {"2020": short_calendar()}, expected, closes)
        self.assertEqual(exc.exception.issue["dependent_status"], "UNKNOWN")

    def test_missing_event_row_does_not_become_no_event(self):
        row = synthetic_event()
        key = row["year"], row["date"], row["security_id"]
        with self.assertRaisesRegex(run.SourceStop, "EVENT_COUNT_MISMATCH"):
            run.read_events(
                GivenRows({run.EVENTS: []}), {"2020": short_calendar()},
                {key: (row["signal"], 1)}, {key: run.Close(100, "CONDITIONAL", "OK", 1)},
            )

    def test_missing_daily_key_is_a_structural_stop(self):
        expected = {("2019", "2019-01-02", "SYNTHETIC_01"): ("2018-12-31", 1)}
        with self.assertRaisesRegex(run.SourceStop, "MISSING_DAILY_KEY") as exc:
            run.read_closes(GivenRows({}), expected)
        self.assertEqual(exc.exception.issue["key"], "2019/2019-01-02/SYNTHETIC_01")

    def test_nontrading_event_date_cannot_be_shifted_to_build_right(self):
        row = synthetic_event(trading="0")
        key = row["year"], row["date"], row["security_id"]
        with self.assertRaisesRegex(run.SourceStop, "EVENT_WITHOUT_TRADING_COVERAGE"):
            run.read_events(
                GivenRows({run.EVENTS: [row]}), {"2020": short_calendar()},
                {key: (row["signal"], 1)}, {key: run.Close(100, "CONDITIONAL", "OK", 1)},
            )


class ArchivedPanel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.study, cls.versions = run.load_study(ROOT)
        cls.rows, cls.details = run.evaluate(cls.study)
        cls.summary = run.summarize(cls.study, cls.rows, cls.details)

    def test_complete_source_grid_and_events(self):
        count = self.summary["total"]
        self.assertEqual(len(self.study.closes), 28_404)
        self.assertEqual((count["daily_keys_without_event"], count["event_rows"]), (27_966, 438))
        self.assertEqual(count["event_classes"], {
            "POSITIVE_RATE": 384, "ZERO_RATE": 0, "UNKNOWN_RATE": 51, "QUANTITY_CHANGE": 3, "UNSUPPORTED_EVENT": 0,
        })
        self.assertEqual([len(c.day_window) for c in self.study.calendars.values()], [252, 252, 252])
        self.assertNotIn((run.PANEL / "marks.csv").as_posix(), self.versions["sha256"])

    def test_last_signal_has_no_horizon_and_all_unknowns_keep_their_keys(self):
        total = self.summary["total"]
        self.assertEqual((total["full_signal_pairs"], total["full_keys"], total["no_horizon_keys"]), (33, 528, 48))
        self.assertEqual((total["outcome_conditional_keys"], total["outcome_unknown_keys"]), (514, 14))
        self.assertEqual(total["unknown_with_priced_boundaries"], 14)
        for row in self.summary["unknown_intervals"]:
            self.assertTrue(row["price_gaps"] and row["event_blockers"])
            self.assertIsNotNone(row["entry_cents"])
            self.assertIsNotNone(row["exit_cents"])
            self.assertIsNone(row["accrued_usd"])
            self.assertIsNone(row["return_paid_bp"])
        for row in self.rows:
            if row["status"] == "NO_HORIZON":
                self.assertIsNone(row["exit"])
                self.assertNotIn("return_accrued_bp", row)

    def test_use_next_window_price_at_exit_and_old_book_at_boundary(self):
        a, b = self.summary["examples"]["adjacent_boundary"]
        self.assertEqual(a["event_date"], "2019-11-01")
        self.assertEqual(a["exit"], b["entry"])
        self.assertEqual(a["eligibility"], "INCLUDED")
        self.assertEqual(b["eligibility"], "EXCLUDED_ENTRY")
        self.assertEqual(a["cash_usd"], Fraction(313, 400))
        by_signal = {r["signal"]: r for r in self.rows if r["year"] == "2019" and r["security_id"] == a["security_id"]}
        self.assertEqual(by_signal[a["signal"]]["exit_cents"], by_signal[b["signal"]]["entry_cents"])
        self.assertEqual((a["paid_by_exit"], b["paid_by_exit"]), (False, None))
        self.assertLess(by_signal[b["signal"]]["accrued_usd"], a["cash_usd"])

    def test_first_accrued_vs_paid_has_exact_bp(self):
        witness = self.summary["examples"]["accrued_minus_paid_bp"]
        row = witness["interval"]
        self.assertEqual((row["security_id"], row["entry"], row["exit"]), ("CUSIP.018802108", "2019-01-02", "2019-02-01"))
        self.assertEqual((row["accrued_usd"], row["paid_by_exit_usd"], row["available_at_exit_open_usd"]), (Fraction(71, 200), 0, 0))
        self.assertEqual(row["accrued_minus_paid_bp"], Fraction(71_000, 823))
        self.assertEqual(row["return_accrued_bp"] - row["return_paid_bp"], row["accrued_minus_paid_bp"])

    def test_first_paid_vs_open_has_exact_bp(self):
        witness = self.summary["examples"]["paid_minus_available_bp"]
        row, event = witness["interval"], witness["events"][0]
        self.assertEqual((row["security_id"], row["exit"]), ("CUSIP.337932107", "2019-03-01"))
        self.assertEqual(event["plan_close"], row["exit"])
        self.assertEqual(event["available_open"], "2019-03-04")
        self.assertEqual(row["paid_minus_available_bp"], Fraction(190_000, 1939))

    def test_timing_counts_and_no_cross_year_roll(self):
        total = self.summary["total"]
        self.assertEqual((
            total["plan_close_carried_to_later_window"], total["opening_carried_to_later_window"],
            total["known_events_scheduled_on_nontrading_day"], total["plan_close_outside"], total["availability_outside"],
        ), (251, 280, 16, 22, 31))
        outside = self.summary["examples"]["opening_outside"]
        self.assertEqual(outside["plan_close"], "2019-12-31")
        self.assertEqual(outside["available_status"], "OUTSIDE")
        self.assertIn("2019-12-31", self.study.calendars["2020"].trading)
        self.assertIsNone(outside["available_open"])

    def test_delta_counts_and_identity_for_every_usable_key(self):
        total = self.summary["total"]
        self.assertEqual((
            total["valid_keys_accrued_differs_from_paid"], total["valid_keys_paid_differs_from_available"],
            total["valid_keys_accrued_differs_from_available"], total["keys_with_entry_event"], total["keys_with_exit_event"],
        ), (96, 24, 120, 3, 3))
        for row in self.rows:
            if row["status"] != "CONDITIONAL":
                continue
            self.assertGreaterEqual(row["accrued_usd"], row["paid_by_exit_usd"])
            self.assertGreaterEqual(row["paid_by_exit_usd"], row["available_at_exit_open_usd"])
            self.assertEqual(row["accrued_minus_paid_bp"] + row["paid_minus_available_bp"], row["accrued_minus_available_bp"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
