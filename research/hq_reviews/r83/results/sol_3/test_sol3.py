"""Авторские проверки изоляции и зависимости прав R83."""

from copy import deepcopy
from fractions import Fraction
import hashlib
import importlib.util
import json
from pathlib import Path
import unittest


def load_runner():
    spec = importlib.util.spec_from_file_location("r83_sol3_runner", Path(__file__).with_name("run.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


run = load_runner()
feed, adapter = run.feed, run.adapter
ROOT = Path(__file__).resolve().parents[5]


class Study(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = run.Inputs(ROOT)
        cls.by_year, cls.trading, cls.windows, _ = run.build_calendar(source)
        cls.queries, cls.validated, cls.slices, cls.unsupported, cls.cuts, cls.reverse = run.inspect_feed(source, cls.windows)
        cls.feed_cases, cls.august = run.feed_probes(cls.queries, cls.validated)
        run.verify_fixture_ids(source)
        experiment = run.Experiment()
        cls.exit = run.exit_history(experiment, cls.by_year, cls.trading, cls.windows)
        cls.endpoint = run.endpoint_example(experiment, cls.by_year, cls.trading, cls.windows)
        cls.differences, cls.effect = run.basis_experiment(experiment, cls.by_year, cls.trading, cls.windows)
        cls.probes = {(row["case"], row["condition"]): row for row in experiment.evidence}

    def test_calendar_all_slices_and_physical_cutoffs(self):
        self.assertEqual(len(self.slices), 504)
        self.assertEqual(self.reverse, 504)
        self.assertEqual(len(self.cuts), 48)
        self.assertEqual({row["edge"] for row in self.cuts}, {"FIRST", "LAST"})
        self.assertTrue(all(row["status"] == "OK" for row in self.cuts))
        for year in run.YEARS:
            self.assertEqual(len([s for s in self.slices if s["year"] == year]), 252)
            self.assertEqual(len([c for c in self.cuts if c["year"] == year]), 24)

    def test_exact_slice_shape_and_independent_digest(self):
        first = self.slices[0]
        selected = self.validated[first["year"], first["date"]]
        self.assertEqual(set(selected), {"status", "year", "signal", "date", "active", "payload"})
        self.assertEqual(set(selected["payload"]), {"ids", "coverage", "events"})
        self.assertEqual(selected["payload"]["ids"], sorted(selected["payload"]["coverage"]))
        for key in ("active", "payload"):
            encoded = json.dumps(selected[key], sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
            self.assertEqual(first[f"{key}_sha256"], hashlib.sha256(encoded).hexdigest())

    def test_unknown_events_stay_verbatim(self):
        selected = self.validated["2019", "2019-02-13"]
        event = next(row for row in selected["payload"]["events"] if row["status"] == "STOP")
        raw = self.queries["2019", "2019-02-13"]["events"]
        self.assertIn(event, raw)
        self.assertEqual(event["cash_usd"], "")
        self.assertEqual(event["scheduled"], "")
        self.assertEqual(selected["status"], "OK")
        self.assertEqual(len(self.unsupported), 40)
        self.assertTrue(all(row["current_position"] == "UNKNOWN" for row in self.unsupported))

    def test_august_close_belongs_to_old_signal(self):
        query = self.queries["2021", "2021-08-31"]
        self.assertEqual(query["signal"], "2021-07-30")
        self.assertEqual(self.august["next_window_signal"], "2021-08-31")
        self.assertEqual(len(self.august["entering_active"]), 7)
        response = feed.select({**query, "active": self.queries["2021", "2021-09-01"]["active"]})
        self.assertEqual(response["status"], "STOP")
        self.assertEqual(response["issues"][0]["reason"], "ACTIVE_ORDER_MISMATCH")

    def test_dated_rows_reject_wrong_year_later_rows_and_price_fields(self):
        query = self.queries["2021", "2021-08-31"]
        row = query["rows"][0]
        for bad, reason in (
            ({**row, "year": "2019"}, "ROW_OUTSIDE_DATED_SLICE"),
            ({**row, "date": "2021-09-01"}, "ROW_OUTSIDE_DATED_SLICE"),
            ({**row, "cents": "1000"}, "INVALID_ROW_SHAPE"),
        ):
            with self.subTest(reason=reason):
                response = feed.select({**query, "rows": [bad, *query["rows"][1:]]})
                self.assertEqual(response["status"], "STOP")
                self.assertEqual(response["issues"][0]["reason"], reason)
                self.assertNotIn("payload", response)

    def test_order_and_coverage_of_distinct_event_kinds(self):
        query = deepcopy(self.queries["2019", "2019-02-13"])
        event = query["events"][0]
        sid = event["security_id"]
        change = {**event, "kind": "splits", "status": "STOP", "cash_usd": "", "scheduled": "", "rows": "2"}
        query["events"].append(change)
        next(row for row in query["rows"] if row["security_id"] == sid)["event_rows"] = "3"
        selected = feed.select(query)
        self.assertEqual(selected["status"], "OK")
        self.assertEqual(selected["payload"]["coverage"][sid], 3)
        self.assertEqual(feed.select({**query, "rows": list(reversed(query["rows"])), "events": list(reversed(query["events"]))}), selected)
        missing = {**query, "events": [row for row in query["events"] if row != change]}
        self.assertEqual(feed.select(missing)["issues"][0]["reason"], "COVERAGE_EVENT_MISMATCH")
        duplicated = {**query, "events": [*query["events"], event]}
        self.assertEqual(feed.select(duplicated)["issues"][0]["reason"], "DUPLICATE_EVENT")

    def test_unknown_coverage_is_not_zero(self):
        query = deepcopy(self.queries["2019", "2019-01-02"])
        query["rows"][0]["event_rows"] = ""
        result = feed.select(query)
        self.assertEqual(result["status"], "STOP")
        self.assertEqual(result["issues"][0]["reason"], "INVALID_COUNT")

    def test_old_right_is_paid_after_sale_without_sid_in_new_ids(self):
        sold = self.probes["past_right", "SOLD_AND_NOT_IN_IDS"]
        held = self.probes["past_right", "STILL_HELD"]
        self.assertNotIn(run.A, sold["account_before"]["stock"])
        self.assertNotIn(run.A, sold["coverage"])
        self.assertEqual(sold["response"]["paid"], held["response"]["paid"])
        self.assertEqual(sold["response"]["paid_micro"], 4_000_000)
        self.assertEqual(self.exit["sale_date"], "2021-02-01")
        self.assertEqual(self.exit["pay_close"], "2021-02-08")

    def test_unsupported_event_stops_only_dependent_book(self):
        allowed = self.probes["unsupported_event", "ZERO_INCOMING_QUANTITY"]
        stopped = self.probes["unsupported_event", "POSITIVE_INCOMING_QUANTITY"]
        self.assertEqual(allowed["response"]["earned"], [])
        self.assertEqual(allowed["response"]["paid_micro"], 4_000_000)
        self.assertEqual(allowed["response"]["diagnostics"][0]["source_status"], "UNKNOWN")
        self.assertEqual(set(stopped["response"]), {"status", "issues"})
        self.assertEqual(stopped["status"], "STOP")
        self.assertEqual(stopped["last_confirmed"], "2021-02-05")
        self.assertEqual(stopped["reason"], "UNSUPPORTED_EVENT_TERMS")

    def test_missing_event_stops_even_with_zero_holdings(self):
        missing = self.probes["event_coverage", "POSITIVE_COUNT_NO_RECORD"]
        self.assertEqual(missing["account_before"]["stock"], {})
        self.assertEqual(missing["status"], "STOP")
        self.assertEqual(missing["reason"], "COVERAGE_EVENT_MISMATCH")

    def test_last_session_close_is_distinct_from_next_start(self):
        self.assertEqual(self.endpoint["date"], "2019-12-31")
        self.assertEqual(self.endpoint["available_open"], "OUTSIDE")
        closed = self.probes["year_boundary", "PAY_ON_LAST_CLOSE"]["response"]
        outstanding = self.probes["year_boundary", "PLANNED_OUTSIDE"]["response"]
        self.assertEqual((closed["paid_micro"], closed["rights"]), (4_000_000, []))
        self.assertEqual(outstanding["paid_micro"], 0)
        self.assertEqual(outstanding["rights"][0]["amount_micro"], 4_000_000)
        self.assertEqual(outstanding["rights"][0]["planned"], "OUTSIDE")

    def test_q_after_basis_affects_amount_or_timing(self):
        self.assertEqual(self.effect["one_dividend_wrong_minus_correct_earned_micro"], -4_000_000)
        self.assertEqual(Fraction(self.effect["one_dividend_nav_diff_bp_of_start"]), Fraction(-2, 5))
        self.assertEqual(self.effect["two_dividends_total_earned_each_micro"], 4_000_000)
        self.assertEqual(self.effect["two_dividends_wrong_minus_correct_available_at_decision_micro"], 4_000_000)
        self.assertEqual(self.effect["wrong_available_open"], "2021-02-02")
        self.assertEqual(self.effect["correct_available_open"], "2021-03-01")
        self.assertTrue(all(
            row["paid_by_close_micro"] + row["open_rights_after_close_micro"] == row["nav_addition_micro"]
            for row in self.differences
        ))

    def test_signal_day_payment_is_in_nav_but_not_available_at_open(self):
        day = "2021-02-26"
        result = {
            (row["case"], row["condition"]): row
            for row in self.differences if row["date"] == day
        }
        later = result["one_date_shift", "ORIGINAL_PLAN"]
        earlier = result["one_date_shift", "EARLIER_PLAN"]
        self.assertEqual(later["nav_addition_micro"], earlier["nav_addition_micro"])
        self.assertEqual(later["paid_at_close_micro"], 4_000_000)
        self.assertEqual(later["available_at_open_micro"], 0)
        self.assertEqual(earlier["available_at_open_micro"], 4_000_000)

    def test_adapter_refuses_outside_fixture_and_non_synthetic_mode(self):
        query = run.request("2021", "2021-02-01", {}, [], [], self.by_year, self.trading, self.windows)
        allowed = adapter.process(query)
        self.assertEqual(allowed["status"], "OK")
        outside = "CUSIP.ZZ0000099"
        denied = adapter.process({**query, "ids": [outside], "coverage": {outside: 0}})
        self.assertEqual(denied["status"], "STOP")
        self.assertEqual(denied["issues"][0]["reason"], "INVALID_SYNTHETIC_SECURITY")
        self.assertTrue(denied["issues"][0]["key"].endswith(outside))
        self.assertEqual(adapter.process({**query, "synthetic": False})["issues"][0]["reason"], "SYNTHETIC_REQUIRED")


if __name__ == "__main__":
    unittest.main(verbosity=2)
