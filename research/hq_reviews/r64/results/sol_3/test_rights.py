"""Авторские проверки общего вызова, границ и искусственной очереди прав"""

import tempfile
import unittest
from copy import deepcopy
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

from run import demo, module, pins, rights, rules, run, waits

cal = module("r58_calendar_for_r64_tests", rights.HQ / "r58/common.py")
practice = rights.practice


class CalendarTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows, cls.coverage, cls.signals = waits.calendar_report(rights.ROOT, cal, rules)
        cls.summary = {(r["window_signal"], r["activity"], r["phase"]): r
                       for r in waits.summarize(cls.rows, cls.coverage, cls.signals)}

    def test_hashes_coverage_records_zero_and_missing_are_separate(self):
        self.assertEqual(len(pins(rights.ROOT)), 64)
        self.assertEqual((len(self.signals), len(self.coverage), len(self.rows)), (12, 252, 152))
        a = self.summary["ALL", "ALL", "pay"]
        self.assertEqual((a["registered"], a["no_source_row"], a["unknown_terms"], a["zero_rights"],
                          a["positive_rights"], a["shifted_non_session"]), (152, 10167, 14, 0, 138, 4))
        self.assertTrue(all(r["actual_payment"] == "UNKNOWN" and r["actual_spendability"] == "UNKNOWN" for r in self.rows))
        basis = [r for r in self.rows if r["issue"] == "UNRESOLVED_BASIS"]
        self.assertEqual([(r["symbol"], r["terms_status"], r["pay_close"]) for r in basis], [("PFE", "STOP", "UNKNOWN")])
        self.assertEqual(sum(r["scope"] == "UNKNOWN_TERMS" and r["pay_lo30"] == "UNKNOWN" for r in self.rows), 14)

    def test_exact_bounds_and_active_other_totals(self):
        a, b = self.summary["ALL", "ALL", "pay"], self.summary["ALL", "ALL", "spend"]
        self.assertEqual((a["completed"], a["censored"], a["lower_sum_sessions"], a["upper_sum_sessions"]), (125, 13, 2107, 2340))
        self.assertEqual((b["completed"], b["censored"], b["lower_sum_sessions"], b["upper_sum_sessions"]), (124, 14, 2245, 2465))
        self.assertEqual(Fraction(a["mean_30_lower"]), Fraction(2107, 138))
        self.assertEqual(Fraction(a["mean_30_upper"]), Fraction(2340, 138))
        self.assertEqual(Fraction(b["mean_30_lower"]), Fraction(2245, 138))
        self.assertEqual(Fraction(b["mean_30_upper"]), Fraction(2465, 138))
        for phase in ("pay", "spend"):
            active, other = (self.summary["ALL", group, phase] for group in ("ACTIVE", "OTHER"))
            self.assertEqual((active["positive_rights"], other["positive_rights"]), (57, 81))
        dec = self.summary["2020-11-30", "ALL", "pay"]
        self.assertEqual((dec["completed_only_mean_30"], dec["mean_30_lower"], dec["mean_30_upper"],
                          dec["completed_only_vs_bounds"]), ("11", "223/19", "24", "BELOW_BOUND"))
        self.assertEqual(a["completed_only_vs_bounds"], "WITHIN_BOUND")

    def test_non_session_and_end_of_calendar_are_different(self):
        fe = next(r for r in self.rows if r["symbol"] == "FE")
        self.assertEqual((fe["planned"], fe["pay_close"], fe["spend_open"], fe["plan_to_close_days"]),
                         ("2020-03-01", "2020-03-02", "2020-03-03", 1))
        g = next(r for r in self.rows if r["pay_close"] == "2020-12-30")
        self.assertEqual((g["symbol"], g["pay_status"], g["spend_status"], g["spend_open"]),
                         ("GILD", "COMPLETE", "RIGHT_CENSORED", "OUTSIDE_CALENDAR"))
        self.assertEqual(g["spend_lo30"], g["spend_hi30"])
        self.assertEqual(g["spend_lo30"], g["pay_sessions"] + 1)
        for row in self.rows:
            if row["pay_status"] == "RIGHT_CENSORED":
                self.assertEqual(row["pay_lo30"], min(30, row["followup_sessions"] + 1))
                self.assertEqual((row["pay_hi30"], row["spend_hi30"]), (30, 30))
                self.assertEqual(row["spend_lo30"], min(30, row["followup_sessions"] + 2))

    def test_signals_include_origin_close_exclude_pay_close(self):
        _, hist, per_signal = waits.distributions(self.rows, self.signals)
        all_misses = {r["signals_missed"]: r["events"] for r in hist if r["activity"] == "ALL"}
        self.assertEqual(all_misses, {0: 55, 1: 80, 2: 3})
        self.assertEqual(sum(r["rights_not_in_cash"] for r in per_signal if r["activity_at_origin"] == "ALL"), 86)
        cag = next(r for r in self.rows if r["symbol"] == "CAG" and r["origin"] == "2020-10-30")
        self.assertEqual((cag["missed_dates"], cag["pay_close"], cag["spend_open"]),
                         ("2020-10-30 2020-11-30", "2020-12-02", "2020-12-03"))
        same_close = next(r for r in self.rows if r["pay_close"] == r["first_eligible_signal"])
        self.assertNotIn(same_close["pay_close"], same_close["missed_dates"].split())

    def test_static_outputs_survive_a_separate_practice_stop(self):
        with tempfile.TemporaryDirectory() as work, patch.object(demo, "examples", side_effect=rules.ContractError(
                "STOP", "E/2020-02-03", "SYNTHETIC_FAILURE")):
            out = Path(work) / "out"
            status = run(rights.ROOT, out)
            self.assertEqual((status["static_status"], status["practice_status"]), ("OK", "STOP"))
            self.assertEqual(status["issues"], [{"key": "E/2020-02-03", "reason": "SYNTHETIC_FAILURE", "part": "PRACTICE"}])
            self.assertTrue((out / "wait_summary.csv").is_file())
            self.assertFalse((out / "practice_windows.csv").is_file())


class SyntheticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.example = practice.Example()
        cls.flows, cls.windows, cls.terminal = demo.examples(practice, rights.process, rules)

    def incoming(self, model="E", with_stock=True):
        stock = {practice.IDS[15]: 7} if with_stock else {}
        return demo.request(self.example, model, "2020-02-03", demo.account(model, "2020-01-31", stock))

    def test_two_full_rights_stands_stay_independent(self):
        self.assertEqual({m: sum(r["sessions"] for r in self.windows if r["model"] == m) for m in ("E", "C")},
                         {"E": 252, "C": 252})
        for m, earned, paid in (("E", 98_500_000, 93_500_000), ("C", 0, 0)):
            r = [r for r in self.windows if r["model"] == m]
            self.assertEqual((sum(x["earned_count"] for x in r), sum(x["paid_count"] for x in r)), (23, 22))
            self.assertEqual((sum(x["earned_micro"] for x in r), sum(x["paid_micro"] for x in r)), (earned, paid))
        self.assertEqual({(r["model"], r["planned"], r["amount_micro"]) for r in self.terminal},
                         {("E", "2021-01-08", 5_000_000), ("C", "2021-01-08", 0)})
        paid = [(r["model"], r["security_id"], r["origin"]) for r in self.flows if r["action"] == "PAID"]
        self.assertEqual(len(paid), len(set(paid)))

    def test_before_sale_entitlement_persists_without_stock_and_rolls_window(self):
        sold = [r for r in self.flows if r["model"] == "E" and r["origin"] == "2020-02-03" and r["security_id"] == practice.IDS[15]]
        self.assertEqual([(r["action"], r["date"], r["shares_before"], r["shares_after"], r["amount_micro"]) for r in sold],
                         [("EARNED", "2020-02-03", 7, 0, 3_500_000), ("PAID", "2020-02-05", 0, 0, 3_500_000)])
        crossing = [r for r in self.flows if r["model"] == "E" and r["origin"] == "2020-01-31"]
        self.assertEqual({(r["action"], r["date"], r["signal"]) for r in crossing},
                         {("EARNED", "2020-01-31", "2019-12-31"), ("PAID", "2020-02-03", "2020-01-31")})

    def test_same_day_origination_and_payment_do_not_duplicate(self):
        request = self.incoming()
        request["events"][0]["scheduled_date"] = request["date"]
        original = deepcopy(request)
        got = rights.process(request)
        self.assertEqual(request, original)
        self.assertEqual((got["status"], got["earned_micro"], got["paid_micro"], got["rights"]), ("OK", 3_500_000, 3_500_000, []))
        self.assertEqual(got["earned"], got["paid"])
        self.assertEqual(got["actual_spendability"], "UNKNOWN")
        next_account = demo.account("E", "2020-02-03", rights=got["rights"], credited=got["paid_micro"])
        nxt = rights.process(demo.request(self.example, "E", "2020-02-04", next_account))
        self.assertEqual((nxt["earned_micro"], nxt["paid_micro"], nxt["rights"]), (0, 0, []))

    def test_weekend_plan_in_previous_window(self):
        old = dict(security_id=practice.IDS[0], origin="2020-01-31", planned="2020-02-01", amount_micro=5_000_000)
        state = demo.account("E", "2020-01-31", rights=[old])
        resp = rights.process(demo.request(self.example, "E", "2020-02-03", state))
        self.assertEqual((resp["status"], resp["paid"], resp["paid_micro"]), ("OK", [old], 5_000_000))

    def test_unknown_event_preserved_for_zero_holding_stops_positive_position(self):
        no_holding, held = self.incoming("C", False), self.incoming()
        for request in (no_holding, held):
            request["events"][0]["cash_failure"] = "True"
        a, b = rights.process(no_holding), rights.process(held)
        self.assertEqual((a["status"], a["earned"], a["diagnostics"][0]["status"]), ("OK", [], "UNKNOWN"))
        self.assertEqual((b["status"], b["issues"][0]["reason"]), ("STOP", "UNSUPPORTED_EVENT_TERMS"))

    def test_exact_missing_coverage_and_external_pin_for_internally_consistent_deletion(self):
        cases = {r["case"]: r for r in demo.tamper_checks(practice, rights.process)}
        missing = cases["MISSING_EVENT_AND_COVERAGE"]
        self.assertEqual((missing["status"], missing["key"], missing["reason"]),
                         ("UNKNOWN", "2020-02-03/SYN.015", "MISSING_COVERAGE"))
        false_absence = cases["FALSE_NO_SOURCE_ROW"]
        self.assertEqual((false_absence["status"], false_absence["earned_micro"], false_absence["matches_independent_input_digest"]),
                         ("OK", 0, False))
        self.assertEqual(cases["MISSING_EVENT"]["reason"], "COVERAGE_EVENT_MISMATCH")
        duplicated = self.incoming()
        duplicated["events"].append(duplicated["events"][0].copy())
        self.assertEqual(rights.process(duplicated)["issues"][0]["reason"], "DUPLICATE_KEY/events")

    def test_request_scope_and_foreign_books_fail_closed(self):
        request = self.incoming()
        a = rights.process(dict(request, prices={}))
        self.assertEqual((a["status"], a["issues"][0]["reason"]), ("STOP", "OUTSIDE_RIGHTS_CONTRACT"))
        request.pop("coverage")
        self.assertEqual(rights.process(request)["status"], "UNKNOWN")
        request = self.incoming()
        self.assertEqual(rights.process(dict(request, model="C"))["issues"][0]["reason"], "BOOK_OR_PREVIOUS_CLOSE_MISMATCH")
        self.assertEqual(rights.process(dict(request, model="H"))["issues"][0]["reason"], "UNKNOWN_BOOK")
        self.assertEqual(rights.process(self.incoming("C"))["issues"][0]["reason"], "CASH_CONTROL_WITH_STOCK")
        adopted = dict(security_id=practice.IDS[0], origin="2020-01-31", planned="2020-02-03", amount_micro=5_000_000)
        fake_cash = demo.account("C", "2020-01-31", rights=[adopted])
        self.assertEqual(rights.process(dict(self.incoming("C", False), account=fake_cash))["issues"][0]["reason"],
                         "CASH_CONTROL_WITH_POSITIVE_STOCK_CLAIMS")


if __name__ == "__main__":
    unittest.main()
