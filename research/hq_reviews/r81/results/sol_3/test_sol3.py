"""Авторские проверки причинности, покрытия и точных сумм R81."""

from copy import deepcopy
from fractions import Fraction
import importlib.util
import json
from pathlib import Path
import unittest


def load_runner():
    spec = importlib.util.spec_from_file_location("r81_sol3_runner", Path(__file__).with_name("run.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


run = load_runner()
adapter = run.adapter
ROOT = Path(__file__).resolve().parents[5]


class RightsAndWaiting(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = run.Inputs(ROOT)
        cls.calendar, cls.coverage, cls.waits = run.static_study(source)
        cls.cases = json.loads(source.raw(run.ARTIFICIAL))
        cls.examples = run.approved_examples(cls.cases, cls.calendar)
        cls.probes = {item["name"]: item for item in run.artificial_probes(cls.cases, cls.calendar)}

    def base_request(self):
        return run.make_request(self.cases[1], "H", self.calendar)

    def test_examples_are_shared_synthetic_and_ordered(self):
        self.assertEqual([(row["case"], row["model"]) for row in self.examples], [
            (1, "H"), (1, "B"), (1, "M"), (2, "H"), (2, "B"), (2, "M"),
        ])
        self.assertTrue(all(row["request"]["synthetic"] and row["response"]["status"] == "OK" for row in self.examples))
        self.assertEqual(self.examples[0]["response"]["registered_events"], 0)
        self.assertEqual(self.examples[0]["response"]["paid"], [])
        self.assertEqual(self.examples[0]["response"]["rights"], [])

    def test_earned_paid_and_zero_right_keys(self):
        response = adapter.process(self.base_request())
        self.assertEqual((response["earned_micro"], response["paid_micro"]), (1_250_000, 3_250_000))
        active, former = self.cases[1]["account"]["stock"]
        zero, positive = response["earned"]
        self.assertEqual((zero["security_id"], zero["amount_micro"]), (active, 0))
        self.assertEqual((positive["security_id"], positive["amount_micro"]), (former, 1_250_000))
        self.assertIn(zero, response["paid"])
        self.assertEqual(response["rights"], [])
        self.assertEqual(response["actual_spendability"], "UNKNOWN")

    def test_pay_after_complete_sale_even_without_that_issue_in_ids(self):
        after = deepcopy(self.probes["fully_sold_before_payment"]["request"])
        still_held = self.probes["held_on_payment"]["response"]
        former = after["account"]["rights"][0]["security_id"]
        self.assertNotIn(former, after["account"]["stock"])
        after["ids"].remove(former)
        del after["coverage"][former]
        response = adapter.process(after)
        self.assertEqual(response["paid"], still_held["paid"])
        self.assertEqual(response["paid_micro"], 1_250_000)
        self.assertEqual(response["earned_micro"], 0)

    def test_weekend_plan_keeps_right_until_next_close(self):
        friday = self.probes["weekend_plan"]["response"]
        (carried,) = friday["rights"]
        self.assertEqual((carried["planned"], carried["amount_micro"]), ("2019-02-02", 1_250_000))
        monday = self.probes["fully_sold_before_payment"]["response"]
        self.assertEqual(monday["paid"], [carried])
        self.assertEqual(monday["rights"], [])

    def test_other_initial_states_share_rule_but_not_dates(self):
        for year in ("2020", "2021"):
            with self.subTest(year=year):
                example = self.probes[f"first_session_{year}"]
                req = deepcopy(example["request"])
                self.assertEqual(req["account"]["date"], f"{int(year)-1}-12-31")
                self.assertEqual(example["response"]["status"], "OK")
                req["account"]["cash_micro"] -= 1
                req["account"]["nav_micro"] -= 1
                self.assertEqual(adapter.process(req)["issues"][0]["reason"], "INVALID_START_STATE")

    def test_outside_right_carried_at_two_distinct_year_ends(self):
        for year, day in (("2020", "2020-12-30"), ("2021", "2021-12-31")):
            with self.subTest(year=year):
                example = self.probes[f"last_session_{year}"]
                (right,) = example["response"]["rights"]
                self.assertEqual((right["origin"], right["planned"], right["amount_micro"]), (day, "OUTSIDE", 500_000))
                self.assertEqual(example["response"]["paid_micro"], 0)
                bad = deepcopy(example["request"])
                bad["events"][0]["scheduled"] = f"{int(year)+1}-01-01"
                self.assertEqual(adapter.process(bad)["issues"][0]["reason"], "PLAN_NOT_WITHIN_START_USE_OUTSIDE")

    def test_unknown_unheld_event_is_diagnostic_but_held_is_stop(self):
        empty = self.probes["unheld_unknown_event"]["response"]
        self.assertEqual(empty["status"], "OK")
        self.assertEqual(empty["earned"], [])
        self.assertEqual(empty["diagnostics"][0]["quantity_before"], 0)
        self.assertEqual(empty["diagnostics"][0]["source_status"], "UNKNOWN")
        held = self.probes["held_unknown"]["response"]
        self.assertEqual(set(held), {"status", "issues"})
        self.assertEqual(held["status"], "STOP")
        self.assertEqual(held["issues"][0]["reason"], "UNSUPPORTED_EVENT_TERMS")

    def test_structural_coverage_gaps_and_double_events(self):
        expected = {
            "missing_coverage": ("UNKNOWN", "MISSING_COVERAGE"),
            "missing_reported_event": ("STOP", "COVERAGE_EVENT_MISMATCH"),
            "duplicate_event": ("STOP", "DUPLICATE_EVENT"),
            "held_split": ("STOP", "UNRESOLVED_BASIS"),
            "held_unscheduled": ("STOP", "MISSING_DIVIDEND_TERMS"),
        }
        for name, pair in expected.items():
            with self.subTest(name=name):
                response = self.probes[name]["response"]
                self.assertEqual((response["status"], response["issues"][0]["reason"]), pair)
                self.assertNotIn("paid", response)

    def test_source_rows_aggregate_cannot_create_a_single_claim(self):
        request = deepcopy(self.base_request())
        event = request["events"][0]
        event["rows"] = "2"
        request["coverage"][event["security_id"]] = 2
        response = adapter.process(request)
        self.assertEqual(response["status"], "STOP")
        self.assertEqual(response["issues"][0]["reason"], "MULTIPLE_SOURCE_EVENTS")

    def test_future_event_is_refused_and_future_calendar_unneeded(self):
        prefix = self.base_request()
        uncut = run.make_request(self.cases[1], "H", self.calendar, full_calendar=True)
        self.assertEqual(adapter.process(prefix), adapter.process(uncut))
        self.assertEqual(self.probes["future_event"]["response"]["issues"][0]["reason"], "EVENT_OUTSIDE_DATED_SLICE")
        self.assertEqual(self.probes["wrong_signal_window"]["response"]["issues"][0]["reason"], "SIGNAL_WINDOW_MISMATCH")

    def test_gap_in_the_known_calendar_is_unknown(self):
        request = self.base_request()
        request["calendar"] = [row for row in request["calendar"] if row["date"] != "2019-01-30"]
        response = adapter.process(request)
        self.assertEqual((response["status"], response["issues"][0]["reason"]), ("UNKNOWN", "CALENDAR_GAP"))

    def test_invalid_prior_amount_book_or_claim_is_rejected(self):
        for field, value, reason in (
            ("model", "B", "BOOK_OR_PREVIOUS_CLOSE_MISMATCH"),
            ("cash_micro", True, "EXPECTED_NONNEGATIVE_INTEGER"),
            ("nav_micro", 0, "NAV_MISMATCH"),
        ):
            with self.subTest(field=field):
                request = self.base_request()
                request["account"][field] = value
                response = adapter.process(request)
                self.assertEqual((response["status"], response["issues"][0]["reason"]), ("STOP", reason))
        request = deepcopy(self.base_request())
        request["account"]["rights"][0]["planned"] = "2019-01-31"
        self.assertEqual(adapter.process(request)["issues"][0]["reason"], "RIGHT_DUE_BY_PREVIOUS_CLOSE")
        request["account"]["rights"][0]["origin"] = "2018-12-27"
        self.assertEqual(adapter.process(request)["issues"][0]["reason"], "ORIGIN_OUTSIDE_VERIFIED_START")

    def test_exact_finite_rate_and_element_types(self):
        for value, reason in (
            ("0.0000001", "SUB_MICRO_DIVIDEND_AMOUNT"),
            ("NaN", "INVALID_DIVIDEND_AMOUNT"),
            ("Infinity", "INVALID_DIVIDEND_AMOUNT"),
            ("-0.125", "INVALID_DIVIDEND_AMOUNT"),
            (True, "INVALID_EVENT_ROW"),
        ):
            with self.subTest(value=value):
                request = deepcopy(self.base_request())
                request["events"][0]["cash_usd"] = value
                response = adapter.process(request)
                self.assertEqual(response["issues"][0]["reason"], reason)

    def test_synthetic_gate_and_input_immutability(self):
        self.assertEqual(self.probes["not_synthetic"]["response"]["issues"][0]["reason"], "SYNTHETIC_REQUIRED")
        request = self.base_request()
        untouched = deepcopy(request)
        adapter.process(request, work=None)
        self.assertEqual(request, untouched)

    def test_static_counts_and_censored_stages(self):
        self.assertEqual(len(self.coverage), 28_404)
        self.assertEqual(len(self.waits), 438)
        total = run.statistics(self.waits)
        self.assertEqual(total["known_dividends"], 384)
        self.assertEqual(total["scheduled_nontrading"], 16)
        self.assertEqual((total["pay"]["exact"], total["pay"]["lower_bound"]), (362, 22))
        self.assertEqual((total["open"]["exact"], total["open"]["lower_bound"]), (353, 31))
        self.assertEqual(total["blocked_reasons"], {"UNRESOLVED_BASIS": 3, "UNSUPPORTED_EVENT_TERMS": 51})

    def test_weekend_wait_uses_sessions_calendar_days_and_usd_days(self):
        sample = next(row for row in self.waits if row["scheduled_nontrading"])
        self.assertEqual(sample["usd_per_share"], Fraction(19, 50))
        self.assertEqual((sample["pay"]["date"], sample["pay"]["sessions"], sample["pay"]["calendar_days"]), ("2019-06-03", 19, 28))
        self.assertEqual((sample["open"]["date"], sample["open"]["sessions"], sample["open"]["calendar_days"]), ("2019-06-04", 20, 29))
        self.assertEqual(sample["pay"]["usd_calendar_days_per_share"], Fraction(266, 25))
        self.assertEqual(sample["open"]["usd_calendar_days_per_share"], Fraction(551, 50))

    def test_outside_waits_have_only_lower_bounds_and_no_invented_dates(self):
        sample = next(row for row in self.waits if row["pay"] and row["pay"]["status"] == "OUTSIDE")
        self.assertEqual(sample["pay"]["date"], None)
        self.assertEqual(sample["open"]["date"], None)
        self.assertEqual(sample["pay"]["bound"], "LOWER_BOUND")
        self.assertEqual((sample["pay"]["sessions"], sample["pay"]["calendar_days"]), (18, 27))
        self.assertEqual((sample["open"]["sessions"], sample["open"]["calendar_days"]), (19, 28))
        self.assertEqual(sample["pay"]["usd_calendar_days_per_share"], Fraction(1647, 80))
        last = next(row for row in self.waits if row["pay"] and row["pay"]["status"] == "CONDITIONAL" and row["open"]["status"] == "OUTSIDE")
        self.assertEqual((last["pay"]["date"], last["open"]["date"]), ("2019-12-31", None))
        self.assertEqual(last["open"]["calendar_days"], last["pay"]["calendar_days"] + 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
