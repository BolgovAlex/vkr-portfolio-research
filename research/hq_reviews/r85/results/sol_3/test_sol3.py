from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest


ROLE = Path(__file__).resolve().parent
ROOT = ROLE.parents[4]
sys.path.insert(0, str(ROLE))

from feed import OUTSIDE, SOURCE_FEED, SOURCE_SHA256, UNKNOWN, load_source_select, select
from run import (BASE, classify_all, cutoff_checks, describe_year, input_versions, load_inputs,
                 query_for, rejection_checks)


class EventDependenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.calendars, cls.windows, cls.observations = load_inputs(ROOT)
        cls.source = staticmethod(load_source_select(ROOT))
        cls.reports = classify_all(cls.observations, cls.windows, cls.calendars, cls.source)

    def query(self, year, day):
        return deepcopy(query_for(self.observations, self.windows, self.calendars[year], day))

    def apply(self, query):
        return select(query, calendar=self.calendars[query["year"]], source_select=self.source)

    def year_rows(self, year):
        reports = {day: r for (y, day), r in self.reports.items() if y == year}
        events = [row for report in reports.values() for row in report["events"]]
        rights = [row for report in reports.values() for row in report["rights_schedule"]]
        return reports, events, rights

    def _artificial_first_day(self):
        query = self.query("2019", "2019-01-02")
        names = {row["security_id"]: f"CUSIP.ZZ{i:07d}" for i, row in enumerate(query["marks"], 1)}
        for part in ("marks", "rows", "events"):
            for row in query[part]:
                row["security_id"] = names[row["security_id"]]
        target = next(row for row in query["rows"] if row["ordinal"] == "1")
        return query, target

    def test_pinned_input_provenance(self):
        version = input_versions(ROOT)
        self.assertEqual(version["base_commit"], BASE)
        self.assertEqual(len(version["sha256"]), 15)
        self.assertEqual(version["sha256"][SOURCE_FEED.as_posix()], SOURCE_SHA256)

    def test_complete_source_counts_and_unsupported_types(self):
        expected = {
            "2019": (8536, 138, 13, 10, 125, {"dividends": 13}),
            "2021": (9549, 148, 27, 10, 121, {"dividends": 25, "splits": 2}),
        }
        for year in expected:
            with self.subTest(year=year):
                days, events, rights = self.year_rows(year)
                report, _ = describe_year(events, rights, days)
                self.assertEqual(len(days), 252)
                self.assertTrue(all(day["status"] == "OK" for day in days.values()))
                self.assertEqual((report["daily_keys_checked"], report["event_coverage_rows"],
                                  report["unsupported"]["rows"], report["unsupported_incoming_possible"]["rows"],
                                  len(rights), report["unsupported_kind"]), expected[year])
                unique_keys = {(row["year"], row["signal"], row["date"], row["security_id"], row["kind"])
                               for row in events}
                self.assertEqual(len(unique_keys), len(events))
                self.assertTrue(all(r["status"] == "STOP" for r in events if r["unsupported"]))

    def test_empty_start_and_no_zero_needed_event_for_new_buy(self):
        for year, day in (("2019", "2019-01-02"), ("2021", "2021-01-04")):
            first = self.reports[year, day]
            self.assertEqual((first["first"], len(first["active"]), first["previous_active"],
                              first["incoming_ids"]), (1, 16, [], []))
        event = self.reports["2021", "2021-01-04"]["events"][0]
        self.assertEqual((event["security_id"], event["group"], event["incoming_possible"],
                          event["incoming_condition"], event["status"]),
                         ("CUSIP.256677105", "NEW", 0, "NEW_BEFORE_FIRST_TRADE", "CONDITIONAL"))

    def test_first_close_carries_prior_and_only_next_day_expands(self):
        for year, calendar in self.calendars.items():
            for signal in calendar.signals[1:]:
                first_day = self.windows[year, signal]["next_session"]
                next_day = calendar.trading[calendar.trading.index(first_day) + 1]
                first = self.reports[year, first_day]
                after = self.reports[year, next_day]
                self.assertEqual(set(first["incoming_ids"]), set(first["previous_active"]))
                self.assertEqual(set(after["incoming_ids"]), set(first["previous_active"]) | set(first["active"]))
                self.assertEqual((first["first"], after["first"]), (1, 0))

    def test_reentry_does_not_inherit_holding_from_old_window(self):
        reentries = []
        for (year, day), report in self.reports.items():
            if not report["first"] or report["previous_signal"] == OUTSIDE:
                continue
            prev_active = set(report["previous_active"])
            old = {r["security_id"] for r in self.observations.marks[year, report["previous_signal"]]}
            reentered = (set(report["active"]) - prev_active) & old
            if reentered:
                reentries.append(reentered)
                self.assertFalse(reentered & set(report["incoming_ids"]))
        self.assertTrue(reentries)

    def test_same_exit_key_later_becomes_old(self):
        pair = (("2021-06-30", "2021-05-28", "EXIT", 1),
                ("2021-08-31", "2021-07-30", "OLD", 0))
        for day, expected_signal, group, possible in pair:
            row = next(r for r in self.reports["2021", day]["events"] if r["security_id"] == "CUSIP.756109104")
            self.assertEqual((row["signal"], row["group"], row["incoming_possible"], row["status"]),
                             (expected_signal, group, possible, "STOP"))
            self.assertEqual(row["actual_holding"], UNKNOWN)

    def test_filter_misses_and_first_potential_by_year(self):
        expected = {"2019": (19, 2, 57, 3, 10, "2019-02-13", "CUSIP.29364G103"),
                    "2021": (20, 1, 66, 17, 9, "2021-03-12", "CUSIP.58933Y105")}
        for year in expected:
            days, events, rights = self.year_rows(year)
            stats, _ = describe_year(events, rights, days)
            first = stats["first_possible_unsupported"]
            self.assertEqual((stats["current_only_false_exclusions"]["rows"],
                              stats["unsupported_current_only_false_exclusions"]["rows"],
                              stats["excluded_new_accrual"]["rows"],
                              stats["unsupported_excluded_new_accrual"]["rows"],
                              stats["unsupported_incoming_possible"]["dates"],
                              first["date"], first["security_id"]), expected[year])

    def test_prior_right_pay_dates_survive_excluded_holding(self):
        for year, ex_date, sid, expected_count in (
            ("2019", "2019-01-31", "CUSIP.723484101", 11),
            ("2021", "2021-02-11", "CUSIP.92939U106", 9),
        ):
            days, events, rights = self.year_rows(year)
            stats, carried = describe_year(events, rights, days)
            claim = next(row for row in carried if (row["date"], row["security_id"]) == (ex_date, sid))
            self.assertEqual((claim["condition"], claim["plan_pay_close"], claim["actual_spendability"]),
                             ("IF_RIGHT_ACCRUED", year + "-03-01", UNKNOWN))
            self.assertNotIn(sid, days[claim["plan_pay_close"]]["incoming_ids"])
            self.assertEqual(stats["conditional_schedules"]["possible_in_year_plan_despite_no_incoming_at_pay_close"],
                             expected_count)

    def test_weekend_payment_and_open_have_separate_dates(self):
        report = self.reports["2021", "2021-03-04"]
        right = next(r for r in report["rights_schedule"] if r["security_id"] == "CUSIP.25746U109")
        self.assertEqual((right["scheduled"], right["plan_pay_close"], right["plan_available_open"],
                          right["plan_first_signal_cash"], right["actual_payment_date"]),
                         ("2021-03-20", "2021-03-22", "2021-03-23", "2021-03-31", UNKNOWN))

    def test_outside_and_last_available_close_remain_distinct(self):
        _, _, rights = self.year_rows("2019")
        outside = [r for r in rights if r["scheduled"] == OUTSIDE]
        self.assertEqual((len(outside), sum(r["incoming_possible_at_origin"] for r in outside)), (9, 3))
        self.assertTrue(all(r["plan_pay_close"] == r["plan_available_open"] == OUTSIDE for r in outside))
        final = next(r for r in rights if r["scheduled"] == "2019-12-31")
        self.assertEqual((final["plan_pay_close"], final["plan_available_open"], final["actual_right_amount"]),
                         ("2019-12-31", OUTSIDE, UNKNOWN))

    def test_same_day_scheduled_payment_not_available_at_same_signal(self):
        calendar = self.calendars["2021"]
        self.assertEqual(calendar.payment_dates("2021-08-31", "2021-08-02", "probe"),
                         ("2021-08-31", "2021-09-01", "2021-09-30"))

    def test_zero_rate_and_absent_schedule_survive_event_output(self):
        query, target = self._artificial_first_day()
        target["event_rows"] = "1"
        query["events"] = [{
            "year": query["year"], "signal": query["signal"], "date": query["date"],
            "security_id": target["security_id"], "trading": "1", "kind": "dividends", "rows": "1",
            "status": "CONDITIONAL", "cash_usd": "0", "ratio": "", "scheduled": "",
        }]
        result = self.apply(query)
        self.assertEqual((result["status"], len(result["events"]), len(result["rights_schedule"])), ("OK", 1, 1))
        event, = result["events"]
        right, = result["rights_schedule"]
        self.assertEqual((event["scheduled"], event["unsupported"], event["incoming_possible"]), (UNKNOWN, 0, 0))
        self.assertEqual((right["plan_pay_close"], right["actual_right_amount"], right["condition"]),
                         (UNKNOWN, UNKNOWN, "NO_NEW_RIGHT_AT_ORIGIN"))

    def test_same_issue_two_kinds_count_source_rows_exactly(self):
        query, target = self._artificial_first_day()
        target["event_rows"] = "3"
        source = {
            "year": query["year"], "signal": query["signal"], "date": query["date"],
            "security_id": target["security_id"], "trading": "1", "rows": "2",
            "status": "STOP", "cash_usd": "", "ratio": "", "scheduled": "",
        }
        query["events"] = [{**source, "kind": "dividends"}, {**source, "kind": "splits", "rows": "1"}]
        out = self.apply(query)
        self.assertEqual((out["status"], out["event_rows_checked"]), ("OK", 3))
        self.assertEqual([r["kind"] for r in out["events"]], ["dividends", "splits"])
        target["event_rows"] = "2"
        self.assertEqual(self.apply(query)["issues"][0]["reason"], "COVERAGE_EVENT_MISMATCH")

    def test_plan_before_accrual_stops_with_event_key(self):
        query, target = self._artificial_first_day()
        target["event_rows"] = "1"
        query["events"] = [{
            "year": query["year"], "signal": query["signal"], "date": query["date"],
            "security_id": target["security_id"], "trading": "1", "kind": "dividends", "rows": "1",
            "status": "CONDITIONAL", "cash_usd": "1", "ratio": "", "scheduled": "2018-12-31",
        }]
        out = self.apply(query)
        self.assertEqual(out["status"], "STOP")
        self.assertIn(target["security_id"], out["issues"][0]["key"])
        self.assertEqual(out["issues"][0]["reason"], "PAYMENT_PLAN_BEFORE_EVENT")

    def test_future_cutoffs_and_reverse_order(self):
        reverse = classify_all(self.observations, self.windows, self.calendars, self.source, reverse=True)
        self.assertEqual(reverse, self.reports)
        cutoffs = cutoff_checks(self.reports, self.observations, self.windows, self.calendars, self.source)
        self.assertEqual(len(cutoffs), 48)
        august = next(row for row in cutoffs if row["date"] == "2021-08-31")
        self.assertEqual((august["last_mark_signal"], august["last_observed_close"],
                          august["known_trading_dates_kept"]), ("2021-07-30", "2021-08-31", 253))

    def test_seven_key_probes(self):
        results = rejection_checks(self.observations, self.windows, self.calendars, self.source)
        self.assertEqual((len(results), sum(r["status"] == "STOP" for r in results)), (7, 6))

    def test_query_is_unchanged_and_json_serializable(self):
        original = self.query("2021", "2021-08-31")
        before = deepcopy(original)
        result = self.apply(original)
        self.assertEqual(original, before)
        self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)


if __name__ == "__main__":
    unittest.main()
