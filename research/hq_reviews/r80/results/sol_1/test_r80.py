import csv
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path


ROLE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROLE))

from reachability import Position, compare_limit, holding_witness, pass_events, step, walk
from run import CALENDAR, CLOSES, INPUTS, build, load_bytes, load_starts, summarize, verify_panel
from tape import CLOSE_FIELDS, Day, Event, Quote, Start, Window, csv_rows


ROOT = ROLE.parents[4]
SIGNAL = "2030-01-01"
FIRST = "2030-01-02"
SECOND = "2030-02-01"
THIRD = "2030-03-01"
STOCK = "SYNTHETIC_01"


def quote(cents):
    return Quote(cents, "CONDITIONAL" if cents is not None else "UNKNOWN", "OK" if cents is not None else "ABSENT")


def purchase(mark: int | None = 100, close: int | None = 100):
    return step(Position(), True, True, quote(mark), quote(close), SIGNAL, FIRST)


class TransitionTests(unittest.TestCase):
    def test_exact_floors_ceilings_equality_and_neighbor_ticks(self):
        self.assertEqual(compare_limit(quote(101), quote(106), True), ("ALLOWED", 106))
        self.assertEqual(compare_limit(quote(101), quote(107), True), ("REFUSED", 106))
        self.assertEqual(compare_limit(quote(101), quote(96), False), ("ALLOWED", 96))
        self.assertEqual(compare_limit(quote(101), quote(95), False), ("REFUSED", 96))

    def test_new_active_with_unknown_price_or_mark_can_be_held(self):
        for mark, close in ((None, 100), (100, None), (None, None)):
            with self.subTest(mark=mark, close=close):
                result = purchase(mark, close)
                self.assertEqual((result.operation, result.price_status), ("BUY_TEST", "UNKNOWN"))
                self.assertTrue(result.after.possible)
                self.assertEqual(holding_witness(result.after, "CLOSE")["status"], "UNKNOWN")
                required = step(result.after, False, True, quote(100), quote(94), SECOND, "2030-02-02")
                self.assertEqual((required.operation, required.price_status), ("EXIT_REQUIRED", "REFUSED"))
                self.assertTrue(required.after.possible)

    def test_buy_refusal_does_not_remove_existing_possible_holding(self):
        current = purchase().after
        denied = step(current, True, True, quote(100), quote(106), SECOND, "2030-02-02")
        self.assertEqual(denied.after, current)
        self.assertEqual(denied.price_status, "REFUSED")
        zero = purchase(100, 106)
        self.assertEqual(zero.operation, "BUY_TEST")
        self.assertFalse(zero.after.possible)

    def test_unproved_exit_and_reentry_after_proved_exit(self):
        current = purchase().after
        unknown = step(current, False, True, quote(None), quote(95), SECOND, "2030-02-02")
        self.assertFalse(unknown.proved_exit)
        self.assertTrue(unknown.after.possible)
        self.assertEqual(unknown.price_status, "UNKNOWN")
        cleared = step(unknown.after, False, True, quote(100), quote(95), THIRD, "2030-03-02")
        self.assertTrue(cleared.proved_exit)
        self.assertFalse(cleared.after.possible)
        returned = step(cleared.after, True, True, quote(100), quote(105), "2030-04-01", "2030-04-02")
        self.assertTrue(returned.after.possible)
        assert returned.after.trace is not None
        self.assertEqual(returned.after.trace.entry.date, "2030-04-02")
        self.assertEqual(returned.after.trace.remaining_after_exits, ())

    def test_tainted_chain_survives_sale_even_with_fresh_clean_entry(self):
        events = (Event("splits", "STOP"),)
        blocked = pass_events(purchase().after, events, SIGNAL, "2030-01-03")
        self.assertTrue(blocked.possible)
        self.assertIsNone(blocked.trace)
        reopened = step(blocked, True, True, quote(100), quote(105), SECOND, "2030-02-02")
        self.assertIsNotNone(reopened.after.trace)
        self.assertIsNotNone(reopened.after.block)
        sale = step(reopened.after, False, True, quote(100), quote(95), THIRD, "2030-03-02")
        self.assertEqual(sale.price_status, "ALLOWED")
        self.assertFalse(sale.proved_exit)
        self.assertTrue(sale.after.possible)
        self.assertEqual(holding_witness(sale.after, "MARK")["status"], "STOP")

    def test_pretrade_event_does_not_block_initial_zero(self):
        stopped = (Event("dividends", "STOP"),)
        self.assertEqual(pass_events(Position(), stopped, SIGNAL, FIRST), Position())
        current = purchase().after
        self.assertEqual(pass_events(current, (Event("dividends", "CONDITIONAL"),), SIGNAL, FIRST), current)

    def test_same_date_close_cannot_supply_a_missing_signal_mark(self):
        start = Start("2030", (SIGNAL, FIRST, SECOND, THIRD), (
            Window(SIGNAL, frozenset({STOCK}), {STOCK: quote(100)}, (
                Day(FIRST, {STOCK: quote(100)}, {}),
                Day(SECOND, {STOCK: quote(101)}, {}),
            )),
            Window(SECOND, frozenset(), {STOCK: quote(None)}, (
                Day(THIRD, {STOCK: quote(100)}, {}),
            )),
        ))
        marks, closes, gaps, _ = walk(start)
        self.assertEqual(marks[1]["composition"], "EXITED")
        self.assertTrue(marks[1]["possible_before"])
        self.assertEqual(closes[1]["cents"], 101)
        self.assertEqual(closes[2]["price_test"], "UNKNOWN")
        self.assertTrue(closes[2]["possible_after"])
        self.assertEqual([(row["phase"], row["date"], row["needed"]) for row in gaps], [("MARK", SECOND, True)])


class PanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, cls.hashes, issues = load_bytes(ROOT)
        if issues:
            raise AssertionError(issues)
        cls.starts, issues = load_starts(cls.data)
        if issues:
            raise AssertionError(issues)
        cls.traces = {year: walk(start) for year, start in cls.starts.items()}
        cls.reports = {year: summarize(start, *cls.traces[year]) for year, start in cls.starts.items()}

    def test_tape_only_and_two_source_manifests(self):
        self.assertEqual(self.data.keys(), set(INPUTS))
        self.assertFalse(any("score" in name or "returns_" in name for name in self.hashes))
        verify_panel(self.data, self.hashes)
        self.assertEqual([len(start.trading) for start in self.starts.values()], [253, 253, 253])
        self.assertEqual([len(start.windows) for start in self.starts.values()], [12, 12, 12])
        self.assertTrue(all(not row["possible_before"] for year, trace in self.traces.items()
                            for row in trace[0] if row["signal"] == self.starts[year].trading[0]))

    def test_minimal_missing_lists_are_unique_and_partition_all_panel_gaps(self):
        expected = {"2019": (245, 4_230, 11, 68), "2020": (242, 4_058, 4, 40), "2021": (273, 4_521, 202, 143)}
        for year, trace in self.traces.items():
            marks, closes, gaps, events = trace
            needed = [row for row in gaps if row["needed"]]
            optional = [row for row in gaps if not row["needed"]]
            keys = {(row["phase"], row["signal"], row["date"], row["security_id"]) for row in gaps}
            self.assertEqual(len(keys), len(gaps))
            self.assertEqual((sum(r["needed"] for r in marks), sum(r["needed"] for r in closes),
                              len(needed), len(optional)), expected[year])
            self.assertTrue(all(row["explanation"]["status"] == "STOP" for row in needed))
            self.assertTrue(all(row["explanation"]["status"] == "NOT_REQUIRED" for row in optional))
            blocked = {(row["date"], row["security_id"], row["kind"]) for row in events if row["needed"]}
            for gap in needed:
                cause = gap["explanation"]["dependency"]
                self.assertIn((cause["date"], gap["security_id"], cause["event_kind"]), blocked)
                self.assertLess(cause["before"]["entry"]["date"], cause["date"])
                self.assertLessEqual(cause["date"], gap["date"])

    def test_first_data_and_operation_boundaries_per_start(self):
        expected = {"2019": ("2019-02-13", 29, 29), "2020": ("2020-06-12", 112, 62), "2021": ("2021-03-12", 47, 47)}
        for year, report in self.reports.items():
            self.assertEqual((report["first_required_price"]["date"], report["all_paths_data_prefix"]["transitions"],
                              report["before_possible_obstacle"]["transitions"]), expected[year])
            self.assertIsNone(report["first_unavoidable_active_mark"])
            self.assertEqual(report["possible_flat_prefix"]["transitions"], 252)
        report = self.reports["2020"]
        self.assertEqual((report["first_ever_active_price_gap"]["date"], report["first_ever_active_price_gap"]["needed"],
                          report["first_ever_active_price_gap"]["last_proved_exit"]), ("2020-03-13", False, "2020-03-02"))
        row = report["first_required_exit_refusal"]
        self.assertEqual((row["date"], row["security_id"], row["limit_cents"], row["cents"]),
                         ("2020-04-01", "CUSIP.023608102", 6_919, 6_773))

    def test_refused_buy_still_requires_price_with_empty_account(self):
        sample = self.reports["2019"]["first_refused_buy_without_holding"]
        self.assertEqual((sample["date"], sample["possible_before"], sample["possible_after"], sample["needed"]),
                         ("2019-02-01", False, False, True))
        self.assertEqual((sample["limit_cents"], sample["cents"]), (16_404, 16_746))

    def test_observed_event_dependencies_and_retained_taint(self):
        self.assertEqual([row["event_stops_on_possible_holding"] for row in self.reports.values()], [11, 4, 18])
        self.assertEqual([row["event_stops_without_holding"] for row in self.reports.values()], [2, 10, 9])
        self.assertEqual([row["proved_exits"] for row in self.reports.values()], [45, 46, 61])
        self.assertEqual([row["allowed_exit_with_retained_stop"] for row in self.reports.values()], [8, 3, 13])
        self.assertEqual([row["reentries"] for row in self.reports.values()], [19, 13, 24])

    def test_bad_event_counter_stops_only_dependent_start(self):
        data = dict(self.data)
        path = CLOSES["2020"]
        rows = csv_rows(data[path], CLOSE_FIELDS, path.as_posix())
        rows[0]["event_rows"] = "99"
        stream = io.StringIO(newline="")
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(CLOSE_FIELDS)
        writer.writerows([row[key] for key in CLOSE_FIELDS] for row in rows)
        data[path] = stream.getvalue().encode()
        accepted, issues = load_starts(data)
        self.assertEqual(set(accepted), {"2019", "2021"})
        self.assertEqual((issues[0]["status"], issues[0]["scope"]), ("STOP", "2020"))
        self.assertIn(rows[0]["security_id"], issues[0]["key"])

    def test_corrupted_hash_and_missing_custody_stay_distinct(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            self.assertEqual(build(root)["summary.json"]["analysis_status"], "UNKNOWN")
            broken = root / CALENDAR
            broken.parent.mkdir(parents=True)
            broken.write_bytes(b"year,date\n")
            receipt = build(root)["summary.json"]
            self.assertEqual(receipt["analysis_status"], "STOP")
            self.assertTrue(any(row["key"] == CALENDAR.as_posix() and row["status"] == "STOP" for row in receipt["issues"]))

    def test_deliverables_keep_unknown_prices_and_stop(self):
        outputs = build(ROOT)
        self.assertEqual(len(outputs), 9)
        receipt = outputs["summary.json"]
        self.assertEqual((receipt["analysis_status"], receipt["extended_model_readiness"], receipt["actual_account"]),
                         ("OK", "STOP", "UNKNOWN"))
        rows = csv.DictReader(io.StringIO(outputs["required_missing.csv"]))
        witnesses = [json.loads(row["explanation"]) for row in rows]
        self.assertEqual(len(witnesses), 217)
        self.assertTrue(all(row["status"] == "STOP" for row in witnesses))


if __name__ == "__main__":
    unittest.main()
