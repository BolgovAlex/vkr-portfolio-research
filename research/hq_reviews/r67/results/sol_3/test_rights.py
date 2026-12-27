"""Авторские проверки зависимости, полноты и вымышленных замен"""

import unittest
from copy import deepcopy
from unittest.mock import patch

from run import adapter, calendar_report, dependency, model_report, module, pins, rules, synthetic


class CalendarTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.daily, cls.events, cls.unknown = calendar_report(adapter.ROOT)

    def test_pins_and_every_covered_calendar_date(self):
        self.assertEqual(len(pins(adapter.ROOT)), 64)
        self.assertEqual((len(self.daily), len(self.events), len(self.unknown)), (252, 152, 14))
        self.assertEqual((len({r["date"] for r in self.daily}), sum(r["known"] for r in self.daily)), (252, 10319))
        for row in self.daily:
            self.assertEqual(row["known"], row["no_source_row"] + row["raw_events"])
            self.assertEqual(row["raw_events"], row["supported"] + row["unknown_cash"] + row["unknown_basis"])
        self.assertEqual(tuple(sum(r[k] for r in self.daily) for k in ("no_source_row", "supported", "unknown_cash", "unknown_basis")),
                         (10167, 138, 13, 1))
        self.assertTrue(any(r["raw_events"] == 0 and r["known"] > 0 for r in self.daily))

    def test_three_strict_and_eleven_conditional_residuals_never_prove_positive_quantity(self):
        possible = [r for r in self.unknown if r["strict_e_possible"]]
        self.assertEqual({(r["date"], r["symbol"]) for r in possible},
                         {("2020-06-12", "MRK"), ("2020-10-08", "T"), ("2020-12-14", "MRK")})
        self.assertEqual({r["scenario_key"] for r in possible}, {r["scenario_key"] for r in self.unknown if r["scenario_key"] != "NONE"})
        self.assertEqual(sum(r["e_possible_with_carried_exit"] for r in self.unknown), 14)
        self.assertTrue(all(r["prior_active"] and r["c_quantity"] == 0 and r["per_share_micro"] == "UNKNOWN" for r in self.unknown))
        for row in self.unknown:
            self.assertEqual(row["strict_e_quantity"], "UNKNOWN" if row["strict_e_possible"] else 0)

    def test_basis_and_old_cash_quantity_are_separate(self):
        pfe = next(r for r in self.unknown if r["symbol"] == "PFE")
        self.assertEqual((pfe["date"], pfe["kind"], pfe["unit_boundary"], pfe["strict_e_if_reached"]),
                         ("2020-11-17", "BASIS", "UNRESOLVED_IF_HELD", "ZERO_AFTER_EXIT_IF_REACHED"))
        dte = next(r for r in self.unknown if r["symbol"] == "DTE")
        self.assertEqual((dte["execution"], dte["past_exit_dates"], dte["kind"], dte["strict_e_quantity"], dte["e_quantity_with_carried_exit"]),
                         ("2020-03-02", "2020-03-02", "CASH", 0, "UNKNOWN"))
        syy = next(r for r in self.events if r["symbol"] == "SYY" and r["date"] == "2020-01-02")
        self.assertEqual((syy["same_day_as_execution"], syy["same_day_new_buy_receives_right"], syy["strict_e_quantity"]),
                         (True, False, 0))

    def test_same_day_prior_inventory_and_post_exit_are_distinct(self):
        a, b = "2019-12-31", "2020-01-31"
        windows = [dict(signal=a, execution="2020-01-02"), dict(signal=b, execution="2020-02-03")]
        active = {a: {"OLD"}, b: {"NEW"}}
        previous = {a: None, b: a}
        rows = [dependency.classify(dict(signal=b, date=d, security_id=s), windows, active, previous)
                for d in ("2020-02-03", "2020-02-04") for s in ("OLD", "NEW")]
        self.assertEqual([(r["strict_e_possible"], r["e_possible_with_carried_exit"]) for r in rows],
                         [(True, True), (False, False), (False, True), (True, True)])
        self.assertFalse(any(r["same_day_new_buy_receives_right"] for r in rows))


class ProtocolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.example = module("r67_test_control_case", adapter.CASE_PATH).Example()
        cls.first = sorted(cls.example.cases)[0]

    def inputs(self):
        x = self.example
        key = x.cases[self.first]["signal"]
        actions, _, pair = x.inputs(key, self.first)
        return x, key, actions, pair

    def test_empty_covered_slice_vs_absent_key(self):
        x, _, _, _ = self.inputs()
        day, signal = x.days[1], x.signals[0]
        actions = x.inputs(signal, day)[0]
        self.assertEqual(actions["events"], [])
        out = adapter.action_slice(signal, day, **actions)
        self.assertEqual(out, actions)
        self.assertIsNot(out["coverage"][0], actions["coverage"][0])
        removed = actions["coverage"].pop()
        fault = adapter.action_slice(signal, day, **actions)
        self.assertEqual((fault["status"], fault["issues"][0]["key"], fault["issues"][0]["reason"]),
                         ("UNKNOWN", f"{day}/{removed['security_id']}", "MISSING_COVERAGE"))

    def test_coverage_duplicates_wrong_date_and_unreported_action(self):
        _, signal, actions, _ = self.inputs()
        dup = deepcopy(actions)
        dup["coverage"].append(dup["coverage"][0].copy())
        moved = deepcopy(actions)
        moved["events"][0]["date"] = "2020-01-15"
        missing = dict(actions, events=[])
        for data, why in ((dup, "DUPLICATE_KEY/coverage"), (moved, "KEY_OUTSIDE_SLICE/events"),
                          (missing, "COVERAGE_EVENT_MISMATCH")):
            with self.subTest(why=why):
                r = adapter.action_slice(signal, self.first, **data)
                self.assertEqual((r["status"], r["issues"][0]["reason"]), ("STOP", why))

    def test_apply_only_to_focal_event_and_keep_order_and_request_unchanged(self):
        _, _, actions, pair = self.inputs()
        original_pair, original_actions = deepcopy(pair), deepcopy(actions)
        actions["coverage"].reverse()
        original_actions["coverage"].reverse()
        positive = adapter.prepare(actions, pair, 7)
        zero = adapter.prepare(actions, pair, 0)
        self.assertEqual((positive["status"], positive["quantity"], positive["applied"]), ("OK", 7, True))
        self.assertEqual(positive["data"]["events"][0], dict(original_actions["events"][0], **pair["changes"]["event"]))
        self.assertEqual(positive["data"]["coverage"], original_actions["coverage"])
        self.assertEqual(positive["data"]["universe"], original_actions["universe"])
        self.assertEqual((zero["status"], zero["applied"], zero["data"]), ("OK", False, original_actions))
        self.assertIsNot(zero["data"]["events"][0], actions["events"][0])
        self.assertEqual((actions, pair), (original_actions, original_pair))

    def test_all_pair_replacements_are_sealed_even_at_zero(self):
        _, _, actions, pair = self.inputs()
        for side, field, value in (("event", "cash_per_share_usd", "0.36"), ("event", "scheduled_date", "2020-01-14"),
                                   ("close", "admissible_close_usd", "1.00"), ("close", "reason", "CHANGED")):
            forged = deepcopy(pair)
            forged["changes"][side][field] = value
            for quantity in (0, 1):
                bad = adapter.prepare(actions, forged, quantity)
                self.assertEqual((bad["status"], bad["issues"][0]["reason"]), ("STOP", "PAIR_OR_CHANGES_MISMATCH"))
        wrong_original = deepcopy(pair)
        wrong_original["original"]["close"]["reason"] = "CHANGED"
        self.assertEqual(adapter.prepare(actions, wrong_original, 1)["issues"][0]["reason"], "PAIR_OR_CHANGES_MISMATCH")

    def test_real_scope_foreign_keys_and_quantities_refused(self):
        _, _, actions, pair = self.inputs()
        for value in (None, -1, 1.0, False, "1"):
            r = adapter.prepare(actions, pair, value)
            self.assertEqual((r["status"], r["issues"][0]["reason"]), ("STOP", "EXPECTED_NONNEGATIVE_INTEGER"))
        self.assertEqual(adapter.prepare(actions, dict(pair, scope="MARKET"), 0)["issues"][0]["reason"], "EXPECTED_SYNTHETIC_SCOPE")
        self.assertEqual(adapter.prepare(actions, dict(pair, date="2020-01-09"), 1)["issues"][0]["reason"], "PAIR_OUTSIDE_PINNED_EXAMPLE")

    def test_source_rows_attested_separately_from_pair(self):
        _, _, actions, pair = self.inputs()
        forged = deepcopy(actions)
        forged["events"][0]["scheduled_date"] = "2020-01-14"
        self.assertEqual(adapter.prepare(forged, pair, 1)["issues"][0]["reason"], "ORIGINAL_EVENT_MISMATCH")
        intact_event = deepcopy(actions)
        intact_event["universe"][-1]["ordinal"] = "77"
        self.assertEqual(adapter.prepare(intact_event, pair, 1)["issues"][0]["reason"], "ACTION_SLICE_MISMATCH")
        missing = adapter.prepare(dict(actions, events=[]), pair, 0)
        self.assertEqual((missing["status"], missing["issues"][0]["reason"]), ("STOP", "COVERAGE_EVENT_MISMATCH"))

    def test_processing_functions_need_no_file_reads(self):
        x, signal, actions, pair = self.inputs()
        req = synthetic.request(x, "E", self.first, signal, actions, {"SYN.001": 1}, [], synthetic.STARTING)
        with patch("pathlib.Path.open", side_effect=AssertionError("Функция полезла в файл")):
            sliced = adapter.action_slice(signal, self.first, **actions)
            prepared = adapter.prepare(sliced, pair, 1)
            actual = adapter.process(dict(req, **prepared["data"]))
        self.assertEqual((actual["status"], actual["earned_micro"], actual["paid_micro"]), ("OK", 350000, 0))


class SyntheticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.signatures, cls.cases, cls.trace, cls.flows, cls.errors = model_report()

    def test_three_dates_positive_and_zero(self):
        self.assertEqual((len(self.signatures), len(self.cases), len(self.trace)), (3, 6, 102))
        positive = [r for r in self.cases if r["model"] == "E"]
        self.assertEqual([(r["new_right_micro"], r["paid_after_trade_micro"], r["focal_right_at_last_day_micro"],
                           r["model_first_spend_open"], r["model_wait_sessions"]) for r in positive],
                         [(350000, 350000, 0, "2020-01-16", 5), (780000, 780000, 0, "2020-07-14", 25),
                          (420000, 0, 420000, "OUTSIDE_CALENDAR", "UNKNOWN")])
        self.assertTrue(all(r["applied"] and r["unprepared_status"] == "STOP" for r in positive))
        for r in self.cases:
            if r["model"] == "C":
                self.assertEqual((r["applied"], r["unprepared_status"], r["rate_micro"], r["new_right_micro"],
                                  r["paid_after_trade_micro"]), (False, "OK", "UNKNOWN", 0, 0))
            self.assertEqual(r["actual_spendability"], "UNKNOWN")

    def test_after_sale_two_rights_on_same_issue_pay_once_each(self):
        sale = next(r for r in self.trace if r["assumed_sale"])
        self.assertEqual((sale["date"], sale["shares_before"], sale["shares_after"], sale["focal_right_close_micro"]),
                         ("2020-07-01", 1, 0, 780000))
        paid = [r for r in self.flows if (r["case"], r["model"], r["action"]) == ("2020-06-05", "E", "PAID")]
        self.assertEqual([(r["origin"], r["date"], r["amount_micro"]) for r in paid],
                         [("2020-07-01", "2020-07-06", 500000), ("2020-06-05", "2020-07-13", 780000)])
        focal = next(r for r in self.trace if (r["case"], r["model"], r["date"]) == ("2020-06-05", "E", "2020-07-14"))
        self.assertEqual((focal["shares_before"], focal["focal_paid_after_trade_micro"], focal["focal_paid_total_micro"]),
                         (0, 0, 780000))

    def test_missing_cash_can_hide_in_unchanged_total_but_double_raises_nav(self):
        wrong = {row["case"]: row for row in self.errors}
        skip = wrong["SKIPPED_CREDIT_RIGHT_KEPT"]
        twice = wrong["DOUBLE_CREDIT"]
        self.assertEqual((skip["cash_deviation_micro"], skip["focal_nav_deviation_micro"], skip["agrees_with_expected_queue"]),
                         (-780000, 0, False))
        self.assertEqual((twice["credit_micro"], twice["focal_nav_deviation_micro"]), (1560000, 780000))
        self.assertTrue(wrong["MODEL"]["agrees_with_expected_queue"])

    def test_past_due_right_in_next_input_requires_stop(self):
        x = module("r67_late_right_case", adapter.CASE_PATH).Example()
        day, origin, signal = "2020-07-14", "2020-06-05", "2020-06-30"
        inputs = x.inputs(signal, day)[0]
        left = [dict(security_id="SYN.016", origin=origin, planned="2020-07-13", amount_micro=780000)]
        req = synthetic.request(x, "E", day, signal, inputs, {}, left, synthetic.STARTING)
        r = adapter.process(req)
        self.assertEqual((r["status"], r["issues"][0]["reason"]), ("STOP", "RIGHT_DUE_BY_PREVIOUS_CLOSE"))


if __name__ == "__main__":
    unittest.main()
