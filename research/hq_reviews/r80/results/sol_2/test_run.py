"""Авторские проверки доступа по фазам и воспроизводимости."""

from dataclasses import replace
import csv
import json
from pathlib import Path
import sys
import tempfile
import unittest


ROLE = Path(__file__).resolve().parent
REPO = ROLE.parents[4]
sys.path.insert(0, str(ROLE))

from adapter import Tape
from audit import analyze, physical_prefix
from run import run
from source import ACTIVE, TapeIssue, load


class NoRead(dict):
    def get(self, *_):
        raise AssertionError("This phase must not consult the other price or event index")


class TapeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.hashes = {}
        cls.raw = load(REPO, cls.hashes)
        cls.tape = Tape(cls.raw)
        cls.summary, cls.tables = analyze(cls.raw, cls.tape)

    def test_pinned_calendar_exact_signal_and_transition_counts(self):
        for year in ("2019", "2020", "2021"):
            self.assertEqual(len(self.tape.schedule.signals[year]), 12)
            self.assertEqual(len(self.tape.schedule.trading[year]), 253)
            self.assertEqual(sum(r[0] == year for r in self.tape.schedule.daily_keys), 252)
        self.assertEqual((self.summary["signal_requests"], self.summary["daily_requests"]), (36, 756))

    def test_signal_never_reads_daily_closes_events_or_future_compositions(self):
        tape = Tape(self.raw)
        tape._closes = NoRead()
        tape._events = NoRead()
        baseline = self.tape.signal_slice("2019", "2019-01-31")
        self.assertEqual(tape.signal_slice("2019", "2019-01-31"), baseline)
        self.assertNotIn("sale_t_plus_2", baseline)
        for row in baseline["entries"]:
            self.assertNotIn("event_index", row)

    def test_daily_never_reads_signal_prices_and_uses_its_own_window(self):
        tape = Tape(self.raw)
        tape._marks = NoRead()
        boundary = tape.daily_slice("2019", "2018-12-31", "2019-01-31")
        self.assertEqual(boundary["status"], "OK")
        self.assertEqual(boundary["window_index"], 1)
        self.assertTrue(boundary["calendar"]["signal"])
        new_sig = self.tape.signal_slice("2019", "2019-01-31")
        self.assertEqual(new_sig["window_index"], 2)
        next_day = tape.daily_slice("2019", "2019-01-31", "2019-02-01")
        self.assertEqual(next_day["window_index"], 2)

    def test_invalid_key_refuses_before_reading_any_market_index(self):
        tape = Tape(self.raw)
        tape._closes = tape._marks = tape._events = NoRead()
        for result in (
            tape.signal_slice("2019", "2019-12-31"),
            tape.signal_slice("2018", "2018-12-31"),
            tape.daily_slice("2019", "2018-12-31", "2019-02-01"),
            tape.daily_slice("2020", "2020-11-30", "2020-12-31"),
            tape.signal_slice("2019", "2018-12-31", ["SYNTHETIC_01"]),
        ):
            self.assertEqual(result["status"], "STOP")
            self.assertNotIn("entries", result)

    def test_gap_is_local_to_requested_security_and_preserves_known_prices(self):
        all_keys = self.tape.signal_slice("2019", "2019-11-29")
        self.assertEqual(all_keys["status"], "UNKNOWN")
        active = [e["security_id"] for e in all_keys["entries"] if e["ordinal"] is not None]
        subset = self.tape.signal_slice("2019", "2019-11-29", active)
        self.assertEqual(subset["status"], "OK")
        self.assertEqual(subset["coverage"]["conditional_prices"], 16)
        absent = self.tape.signal_slice("2019", "2019-11-29", ["CUSIP.G0408V102"])
        self.assertEqual(absent["entries"][0]["price"], {"status": "UNKNOWN", "reason": "ABSENT", "cents": None, "rows": 0})

    def test_unsupported_event_and_unknown_price_are_reported_independently(self):
        result = self.tape.daily_slice("2019", "2019-01-31", "2019-02-13", ["CUSIP.29364G103"])
        self.assertEqual(result["status"], "STOP")
        item = result["entries"][0]
        self.assertEqual(item["price"]["status"], "UNKNOWN")
        self.assertEqual(item["price"]["reason"], "BASIS")
        self.assertEqual(item["event_index"]["status"], "STOP")
        self.assertIsNone(item["event_index"]["items"][0]["cash_usd_per_share"])

    def test_executable_calendar_skips_trading_day_without_settlement(self):
        schedule = self.tape.schedule
        outcome = schedule.sale_t_plus_2("2019", "2019-10-10")
        self.assertEqual(outcome["settlement_days_found"], ["2019-10-11", "2019-10-15"])
        self.assertEqual(outcome["available_open"], "2019-10-16")
        self.assertTrue(schedule.days["2019"]["2019-10-14"]["trading"])
        self.assertFalse(schedule.days["2019"]["2019-10-14"]["settlement"])
        self.assertEqual(self.summary["calendar_mode_differences"], 6)
        self.assertEqual(self.summary["settlement_different_from_second_trading"], 12)

    def test_settlement_only_day_can_count_without_providing_price(self):
        patched = tuple(
            row | {"settlement": "1"} if (row["year"], row["date"]) == ("2019", "2019-10-12") else row
            for row in self.raw.calendar
        )
        tape = Tape(replace(self.raw, calendar=patched))
        result = tape.schedule.sale_t_plus_2("2019", "2019-10-10")
        self.assertEqual(result["settlement_date"], "2019-10-12")
        self.assertEqual(result["available_open"], "2019-10-14")
        self.assertEqual(tape.daily_slice("2019", "2019-09-30", "2019-10-12")["status"], "STOP")

    def test_year_end_distinguishes_settlement_and_accessibility(self):
        due_without_open = self.tape.schedule.sale_t_plus_2("2020", "2020-12-28")
        self.assertEqual(due_without_open["settlement_date"], "2020-12-30")
        self.assertEqual(due_without_open["available_open_status"], "OUTSIDE")
        self.assertIsNone(due_without_open["available_open"])
        no_due = self.tape.schedule.sale_t_plus_2("2020", "2020-12-29")
        self.assertEqual(no_due["settlement_days_found"], ["2020-12-30"])
        self.assertEqual(no_due["settlement_status"], "OUTSIDE")
        self.assertIsNone(no_due["settlement_date"])
        self.assertEqual(len(self.tables["outside_tplus2.csv"]), 9)

    def test_physical_prefix_and_current_fault_controls(self):
        for receipt in self.tables["physical_prefix.csv"]:
            self.assertEqual(receipt["original_sha256"], receipt["prefix_sha256"])
            self.assertTrue(all(receipt[f"{k}_future_rows_removed_in_start"] > 0
                                for k in ("active", "marks", "closes", "events")))
        observed = {row["case"]: row["response_status"] for row in self.tables["required_key_checks.csv"]}
        self.assertEqual(observed, {
            "missing_current_mark": "UNKNOWN", "corrupt_current_ordinal": "STOP",
            "missing_current_event": "STOP", "wrong_year": "STOP", "stale_window": "STOP",
        })

    def test_future_candidate_changes_do_not_affect_a_retained_signal(self):
        cutoff = "2021-08-31"
        before = self.tape.signal_slice("2021", cutoff)
        projected, _ = physical_prefix(self.raw, "2021", cutoff)
        future = next(row for row in self.raw.active if row["year"] == "2021" and row["signal"] > cutoff)
        replay = Tape(replace(projected, active=projected.active + (future | {"ordinal": "99"},)))
        self.assertEqual(before, replay.signal_slice("2021", cutoff))

    def test_duplicate_current_price_and_missing_calendar_row_stop(self):
        first = self.raw.marks[0]
        duplicate = Tape(replace(self.raw, marks=self.raw.marks + (first,)))
        result = duplicate.signal_slice(first["year"], first["signal"], [first["security_id"]])
        self.assertEqual(result["status"], "STOP")
        self.assertIsNone(result["entries"][0]["price"]["cents"])
        removed = tuple(
            row for row in self.raw.calendar if (row["year"], row["date"]) != ("2019", "2019-03-01")
        )
        with self.assertRaisesRegex(TapeIssue, "missing calendar date"):
            Tape(replace(self.raw, calendar=removed))

    def test_ready_scope_counts_and_slice_inventory(self):
        self.assertEqual(self.summary["signal_status_all"], {"OK": 28, "UNKNOWN": 8, "STOP": 0})
        self.assertEqual(self.summary["daily_status_all"], {"OK": 532, "UNKNOWN": 177, "STOP": 47})
        self.assertEqual(self.summary["daily_status_active"], {"OK": 737, "UNKNOWN": 0, "STOP": 19})
        self.assertEqual(len(self.tables["price_gaps.csv"]), 468)
        self.assertEqual(len(self.tables["event_stops.csv"]), 54)
        for year in ("2019", "2020", "2021"):
            self.assertEqual(len(self.tables[f"requests_{year}.csv"]), 264)

    def test_minimal_input_replay_and_sha_failure_outputs(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            self.assertEqual(len(self.hashes), 10)
            for relative in self.hashes:
                item = path / relative
                item.parent.mkdir(parents=True, exist_ok=True)
                item.write_bytes((REPO / relative).read_bytes())
            first, second = path / "first", path / "second"
            self.assertEqual(run(path, first), "OK")
            self.assertEqual(run(path, second), "OK")
            a = {p.name: p.read_bytes() for p in first.iterdir()}
            self.assertEqual(a, {p.name: p.read_bytes() for p in second.iterdir()})
            chapter = a["section.md"].decode()
            self.assertIn(r"\min\{a>S_2(t)", chapter)
            self.assertFalse(any(ord(c) < 32 and c != "\n" for c in chapter))
            count = list(csv.DictReader(a["requests_2019.csv"].decode().splitlines()))
            self.assertEqual(len(count), 264)
            original = (path / ACTIVE).read_bytes()
            (path / ACTIVE).write_bytes(original + b"\n")
            refused = path / "refused"
            self.assertEqual(run(path, refused), "STOP")
            issue = json.loads((refused / "summary.json").read_bytes())["issue"]
            self.assertEqual((issue["key"], issue["scope"]), (ACTIVE, "input provenance"))
            (path / ACTIVE).unlink()
            unknown = path / "unknown"
            self.assertEqual(run(path, unknown), "UNKNOWN")
            self.assertEqual(json.loads((unknown / "summary.json").read_bytes())["issue"]["key"], ACTIVE)


if __name__ == "__main__":
    unittest.main()
