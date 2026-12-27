"""Авторские проверки изоляции, границ выплаты и исправления R81."""

from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import unittest


def load_runner():
    spec = importlib.util.spec_from_file_location("r82_sol3_runner", Path(__file__).with_name("run.py"))
    module = importlib.util.module_from_spec(spec)
    # dataclasses нужен модуль с таким именем в sys.modules.
    import sys
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


run = load_runner()
adapter = run.adapter
ROOT = Path(__file__).resolve().parents[5]


class RightsTransfer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = run.Inputs(ROOT)
        cls.calendars = run.build_calendars(source)
        cls.daily, cls.events, cls.sessions, cls.conditions = run.static_study(source, cls.calendars)
        cls.static = run.summarize_static(cls.sessions, cls.conditions)
        source.raw(run.LEGACY)
        old = run.load_adapter(ROOT / run.LEGACY, "r82_r81_sol3_test")
        cls.snapshots, cls.probes, cls.fixtures, cls.rows, cls.reg = {}, {}, {}, [], []
        for year, calendar in cls.calendars.items():
            fixture = json.loads(source.raw(run.SHARED / f"synthetic_{year}.json"))
            local, reg, cases = run.simulate_rights_only(fixture, calendar, old)
            result, _ = run.probes_for(fixture, calendar, cases)
            cls.rows.extend(local)
            cls.reg.extend(reg)
            cls.snapshots[year] = cases
            cls.probes[year] = {case["name"]: case["response"] for case in result}
            cls.fixtures[year] = fixture

    def assert_rejects_security(self, request, field, invalid):
        result = adapter.process(request)
        self.assertEqual(result["status"], "STOP")
        self.assertEqual(set(result), {"status", "issues"})
        self.assertEqual(result["issues"][0]["reason"], "INVALID_SYNTHETIC_SECURITY")
        self.assertIn(f"/{field}/", f"/{result['issues'][0]['key']}")
        self.assertTrue(result["issues"][0]["key"].endswith(f"/{invalid}"))

    def test_rejects_non_namespace_ids_coverage_events_stock_and_marks(self):
        invalid = "CUSIP.XX0000001"
        for name in ("ids", "coverage", "events", "stock", "marks_cents"):
            with self.subTest(field=name):
                req = deepcopy(self.snapshots["2021"]["second"])
                if name == "ids":
                    req[name][0] = invalid
                elif name == "coverage":
                    key = next(iter(req[name]))
                    req[name][invalid] = req[name].pop(key)
                elif name == "events":
                    req[name][0]["security_id"] = invalid
                else:
                    values = req["account"][name]
                    key = next(iter(values))
                    values[invalid] = values.pop(key)
                self.assert_rejects_security(req, name, invalid)

    def test_rejects_consistent_substitution_even_with_empty_stock(self):
        req = deepcopy(self.snapshots["2021"]["first"])
        old = req["events"][0]["security_id"]
        for invalid in ("CUSIP.XX0000001", "CUSIP.ZZ000000١", "CUSIP.ZZ000001", "CUSIP.ZZ00000001", "CUSIP.ZZ0000001\n"):
            with self.subTest(invalid=invalid):
                changed = deepcopy(req)
                changed["ids"][changed["ids"].index(old)] = invalid
                changed["coverage"][invalid] = changed["coverage"].pop(old)
                changed["events"][0]["security_id"] = invalid
                self.assert_rejects_security(changed, "ids", invalid)

    def test_rejects_non_namespace_security_in_history_queues(self):
        ok = "CUSIP.ZZ0000099"
        invalid = "CUSIP.XX0000001"
        base = self.snapshots["2021"]["departed_payment_request"]
        for name in ("rights", "unsettled", "paid_at_close", "request_paid_at_close"):
            with self.subTest(field=name):
                req = deepcopy(base)
                account = req["account"]
                if name == "rights":
                    item = account[name][0]
                elif name == "unsettled":
                    item = {"security_id": ok, "origin": account["date"], "release": req["date"], "amount_micro": 1}
                    account[name] = [item]
                    account["nav_micro"] += 1
                else:
                    item = {"security_id": ok, "origin": account["date"], "planned": account["date"], "amount_micro": 0}
                    container = account if name == "paid_at_close" else req
                    container["paid_at_close"] = [item]
                self.assertEqual(adapter.process(req)["status"], "OK")
                item["security_id"] = invalid
                self.assert_rejects_security(req, name.removeprefix("request_"), invalid)

    def test_dividend_and_split_share_coverage_but_are_not_duplicates(self):
        base = deepcopy(self.snapshots["2019"]["first"])
        dividend = base["events"][0]
        sid = dividend["security_id"]
        split = {**dividend, "kind": "splits", "status": "STOP", "cash_usd": "", "ratio": "2/1", "scheduled": "", "rows": "2"}
        base["events"].append(split)
        base["coverage"][sid] = 3
        result = adapter.process(base)
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["registered_events"], 2)
        self.assertEqual((result["earned"], result["paid"], result["rights"]), ([], [], []))
        self.assertEqual([row["reason"] for row in result["diagnostics"]], ["NO_INCOMING_POSITION", "UNRESOLVED_BASIS"])

        wrong_count = {**base, "coverage": {**base["coverage"], sid: 2}}
        self.assertEqual(adapter.process(wrong_count)["issues"][0]["reason"], "COVERAGE_EVENT_MISMATCH")
        duplicate = {**base, "events": [dividend, split, dividend], "coverage": {**base["coverage"], sid: 4}}
        self.assertEqual(adapter.process(duplicate)["issues"][0]["reason"], "DUPLICATE_EVENT")

        held = deepcopy(self.snapshots["2019"]["second"])
        sid_held = held["events"][0]["security_id"]
        self.assertGreater(held["account"]["stock"][sid_held], 0)
        another = {**split, "security_id": sid_held, "date": held["date"], "signal": held["signal"]}
        held["events"].append(another)
        held["coverage"][sid_held] += 2
        stopped = adapter.process(held)
        self.assertEqual(stopped["status"], "STOP")
        self.assertEqual(stopped["issues"][0]["reason"], "UNRESOLVED_BASIS")
        self.assertNotIn("earned", stopped)

    def test_calendar_and_event_row_totals(self):
        self.assertEqual(self.static["sessions_checked"], 504)
        self.assertEqual(self.static["event_keys"], 286)
        self.assertEqual(self.static["incoming_positive_stops"], {"UNRESOLVED_BASIS": 2, "UNSUPPORTED_EVENT_TERMS": 38})
        self.assertEqual({y: len(cal.trading) for y, cal in self.calendars.items()}, {"2019": 253, "2021": 253})

    def test_first_close_reproduces_r81_bug_and_fixes_r82(self):
        self.assertEqual(len(self.reg), 6)
        for item in self.reg:
            with self.subTest(year=item["year"], model=item["model"]):
                self.assertEqual(item["date"], {"2019": "2019-01-02", "2021": "2021-01-04"}[item["year"]])
                self.assertEqual(item["stock_before"], {})
                self.assertEqual(item["event"]["security_id"], "CUSIP.ZZ0000002")
                old, fixed = item["r81"], item["r82"]
                self.assertEqual((len(old["earned"]), len(old["paid"]), old["earned"][0]["amount_micro"]), (1, 1, 0))
                self.assertEqual((fixed["earned"], fixed["paid"], fixed["rights"]), ([], [], []))
                self.assertEqual(fixed["diagnostics"][0]["reason"], "NO_INCOMING_POSITION")
                self.assertEqual((fixed["earned_micro"], fixed["paid_micro"]), (0, 0))

    def test_held_zero_rate_retains_key_in_earned_and_paid(self):
        for year in run.YEARS:
            req = self.snapshots[year]["second"]
            resp = adapter.process(req)
            zero = next(row for row in resp["earned"] if row["amount_micro"] == 0)
            self.assertEqual(zero["security_id"], "CUSIP.ZZ0000003")
            self.assertGreater(req["account"]["stock"][zero["security_id"]], 0)
            self.assertIn(zero, resp["paid"])

    def test_positive_rate_without_incoming_quantity_is_not_a_zero_right(self):
        for year in run.YEARS:
            result = self.probes[year]["positive_rate_no_incoming_position"]
            self.assertEqual(result["status"], "OK")
            self.assertEqual((result["earned"], result["paid"], result["rights"]), ([], [], []))
            self.assertEqual(result["diagnostics"][0]["reason"], "NO_INCOMING_POSITION")

    def test_held_unknown_terms_stop_but_unheld_unknown_is_diagnostic(self):
        for year in run.YEARS:
            with self.subTest(year=year):
                results = self.probes[year]
                self.assertEqual(results["unknown_no_incoming_position"]["status"], "OK")
                self.assertEqual(results["unknown_no_incoming_position"]["earned"], [])
                self.assertEqual(results["unknown_no_incoming_position"]["diagnostics"][0]["source_status"], "UNKNOWN")
                for name, reason in (
                    ("split_held", "UNRESOLVED_BASIS"),
                    ("unknown_rate_held", "UNSUPPORTED_EVENT_TERMS"),
                    ("unknown_term_held", "MISSING_DIVIDEND_TERMS"),
                ):
                    self.assertEqual(set(results[name]), {"status", "issues"})
                    self.assertEqual(results[name]["status"], "STOP")
                    self.assertEqual(results[name]["issues"][0]["reason"], reason)

    def test_rights_survive_full_sale_even_when_sid_not_in_daily_ids(self):
        request = deepcopy(self.snapshots["2021"]["departed_payment_request"])
        removed = "CUSIP.ZZ0000001"
        self.assertNotIn(removed, request["account"]["stock"])
        request["ids"].remove(removed)
        del request["coverage"][removed]
        response = adapter.process(request)
        self.assertEqual(request["date"], "2021-02-08")
        self.assertEqual(response["status"], "OK")
        self.assertIn({
            "security_id": removed, "origin": "2021-02-01", "planned": "2021-02-06", "amount_micro": 125_000,
        }, response["paid"])

    def test_all_synthetic_transitions_keep_the_rights_identity_and_outside(self):
        self.assertEqual(len(self.rows), 1512)
        summary = run.synthetic_summary(self.rows, self.snapshots)
        for year in run.YEARS:
            for model in adapter.MODELS:
                with self.subTest(year=year, model=model):
                    result = summary[year][model]
                    self.assertEqual(result["days"], 252)
                    self.assertEqual((result["earned_micro"], result["paid_micro"], result["remaining_micro"]),
                                     (49_375_000, 45_375_000, 4_000_000))
                    self.assertEqual(result["positive_holding_zero_rate_rows"], 11)
            right, = summary[year]["terminal_rights"]
            self.assertEqual((right["planned"], right["origin"], right["amount_micro"]),
                             ("OUTSIDE", adapter.END[year], 4_000_000))

    def test_duplicate_missing_coverage_and_real_mode_are_distinct(self):
        for year in run.YEARS:
            results = self.probes[year]
            for name, status, reason in (
                ("duplicate", "STOP", "DUPLICATE_EVENT"),
                ("missing_coverage", "UNKNOWN", "MISSING_COVERAGE"),
                ("missing_reported_event", "STOP", "COVERAGE_EVENT_MISMATCH"),
                ("real_mode_refused", "STOP", "SYNTHETIC_REQUIRED"),
                ("future_event", "STOP", "EVENT_OUTSIDE_DATED_SLICE"),
            ):
                with self.subTest(year=year, name=name):
                    self.assertEqual(results[name]["status"], status)
                    self.assertEqual(results[name]["issues"][0]["reason"], reason)
                    self.assertNotIn("earned", results[name])

    def test_static_window_on_signal_day_is_still_the_previous_window(self):
        calendar = self.calendars["2019"]
        day = "2019-01-31"
        observed = run.dated_rights(calendar, day, self.daily, self.events)
        self.assertEqual(observed["signal"], "2018-12-31")
        a = next(row for row in self.conditions if row["year"] == "2019" and row["date"] == day)
        self.assertEqual(a["next_signal"], day)
        self.assertNotIn("account", observed)
        self.assertNotIn("prices_cents", observed)

    def test_counts_use_active_dividends_and_preserve_no_decision(self):
        annual = self.static["access_by_year"]
        self.assertEqual(annual["2019"]["keys_by_access"], {"NO_DECISION": 6, "UNKNOWN": 7, "OUTSIDE": 0, "YES": 5, "NO": 44})
        self.assertEqual(annual["2021"]["keys_by_access"], {"NO_DECISION": 5, "UNKNOWN": 5, "OUTSIDE": 0, "YES": 6, "NO": 47})
        outside = next(row for row in self.conditions
                       if row["active"] and row["kind"] == "dividends" and row["payment"] == "OUTSIDE")
        self.assertEqual((outside["next_signal"], outside["access"], outside["available"]),
                         ("NO_DECISION", "NO_DECISION", "OUTSIDE"))

    def test_planned_close_false_yes_and_inclusive_open(self):
        example = self.static["witness_planned_false_yes"]
        self.assertEqual((example["date"], example["next_signal"], example["payment"], example["available"]),
                         ("2019-03-04", "2019-03-29", "2019-03-29", "2019-04-01"))
        self.assertEqual(self.static["access_total"]["false_yes_from_scheduled"], 11)
        self.assertEqual(self.static["access_total"]["false_yes_from_payment_close"], 11)
        self.assertEqual(run.compare_access("2019-04-01", "2019-04-01"), "YES")
        self.assertEqual(run.compare_access("2019-04-01", "OUTSIDE"), "OUTSIDE")
        self.assertEqual(run.compare_access("NO_DECISION", "UNKNOWN"), "NO_DECISION")

    def test_nontrading_due_requires_next_open_after_plan_close(self):
        event = {
            "year": "2021", "date": "2021-01-28", "signal": "2020-12-31", "security_id": "CUSIP.ZZ0000082",
            "trading": "1", "kind": "dividends", "rows": "1", "status": "CONDITIONAL", "cash_usd": "1",
            "ratio": "", "scheduled": "2021-02-07",
        }
        row = run.classify_conditions(event, self.calendars["2021"])
        self.assertEqual((row["payment"], row["available"]), ("2021-02-08", "2021-02-09"))

    def test_static_and_synthetic_outputs_unchanged_after_cutting_future(self):
        snapshot = run.split_source_demo(self.calendars, self.daily, self.events)
        self.assertEqual(snapshot["date"], "2019-03-04")
        self.assertTrue(all(row["date"] == snapshot["date"] for row in snapshot["events"]))
        fixture = self.fixtures["2021"]
        base = self.snapshots["2021"]["second"]
        filtered = {**fixture, "signals": {}, "sessions": {base["date"]: fixture["sessions"][base["date"]]}}
        stripped = run.synthetic_request(filtered, self.calendars["2021"], base["date"], base["account"])
        self.assertEqual(stripped, base)
        self.assertEqual(adapter.process(stripped), adapter.process(base))

    def test_missing_event_row_does_not_turn_into_no_event(self):
        year, day = "2019", "2019-03-04"
        with self.assertRaisesRegex(adapter.ContractError, "COVERAGE_EVENT_MISMATCH"):
            run.rights_slice(self.calendars[year], day, self.daily[year, day], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
