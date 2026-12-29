from collections import Counter
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
import tempfile
import unittest

from ledger import KEY, NO_DECISION, OUTSIDE, UNKNOWN, Refusal, amount, project_claim
from run import probes, summarize
from study import HQ, R88, indexed, load_cases, make_case, read_rows, study, verify_inputs


ROOT = Path(__file__).resolve().parents[5]


def key_for(row):
    return tuple(row[name] for name in KEY)


class StudyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        verify_inputs(ROOT)
        cls.cases, cls.calendars = load_cases(ROOT)
        cls.results = study(cls.cases, cls.calendars)
        cls.summary = summarize(cls.results)
        cls.positions = {key_for(row): row for row in cls.results["positions"]}
        cls.nee = ("2019", "2019-04-30", "2019-05-31", "CUSIP.65339F101")
        cls.o_exit = ("2021", "2021-05-28", "2021-06-30", "CUSIP.756109104")

    def test_population_and_price_scope(self):
        self.assertEqual(list(self.positions), sorted(self.positions))
        self.assertEqual((self.summary["keys"], self.summary["distinct_dates"]), (20, 19))
        self.assertEqual((self.summary["nominal_known"], self.summary["new_nominals"],
                          self.summary["nominal_unknown"]), (17, 13, 3))
        self.assertEqual((self.summary["cta_pairs"], self.summary["cta_exact"]), (7, 7))
        self.assertEqual(self.summary["candidate_signs"], {"POSITIVE": 10, "NEGATIVE": 7, UNKNOWN: 3})
        self.assertTrue(all(row["actual_cash"] == row["actual_credit"] == UNKNOWN
                            for row in self.positions.values()))
        for row in self.positions.values():
            if row["cta_cents"] is not None:
                self.assertEqual(row["cta_price_effect_usd"], 0)
                self.assertEqual(row["change_usd"], row["cta_change_usd"])
            else:
                self.assertIsNone(row["cta_change_usd"])
                self.assertIsNone(row["cta_price_effect_usd"])

    def test_missing_nominal_keeps_valuation_and_first_cash_unknown(self):
        rows = [row for row in self.positions.values() if row["model_rate_usd"] is None]
        self.assertEqual({row["symbol"]: row["rate_reason"] for row in rows},
                         {"MRK": "NO_USD_ROW", "T": "NO_USD_ROW", "O": "ABSENT"})
        for row in rows:
            self.assertGreater(row["candidate_cents"], 0)
            self.assertTrue(all(row[field] is None for field in
                                ("right_usd", "change_usd", "candidate_value_usd", "at_next_signal_usd")))
            self.assertEqual((row["status"], row["next_signal_status"]), (UNKNOWN, UNKNOWN))
        for comp in self.results["comparisons"]:
            if key_for(comp) in {key_for(row) for row in rows}:
                self.assertIsNotNone(comp["r87_change_usd"])
                self.assertIsNone(comp["candidate_minus_r87_usd"])

    def test_nee_valuation_and_two_r87_hypotheses(self):
        row = self.positions[self.nee]
        self.assertEqual((row["right_usd"], row["opening_usd"], row["candidate_value_usd"]), (125, 19_894, 19_946))
        self.assertEqual((row["change_usd"], row["cta_change_usd"]), (52, 52))
        self.assertEqual(row["change_bp_from_open"], Fraction(520_000, 19_894))
        comparisons = {row["method"]: row for row in self.results["comparisons"] if key_for(row) == self.nee}
        secondary, scaled = comparisons["SECONDARY"], comparisons["SCALED"]
        self.assertEqual((secondary["r87_change_usd"], secondary["rate_effect_usd"]),
                         (Fraction("-41.75"), Fraction("93.75")))
        self.assertEqual((secondary["price_effect_usd"], secondary["candidate_strict_flip"]), (0, 1))
        self.assertEqual(scaled["r87_change_usd"], Fraction("51.999997082"))
        self.assertEqual(scaled["candidate_minus_r87_usd"], Fraction("0.000002918"))
        self.assertEqual(scaled["r87_precision_residual_usd"], Fraction("0.000000018"))
        self.assertEqual(self.summary["r87_bridge"]["SCALED"]["strict_sign_flips"], 0)
        self.assertEqual(self.summary["r87_bridge"]["SECONDARY"]["strict_sign_flips"], 1)

    def test_price_and_rate_effects_add_to_published_bridge(self):
        case = next(case for case in self.cases if case.key == self.nee)
        changed = replace(case, cta_cents=case.candidate_cents + Fraction("0.75"))
        result = study([changed], self.calendars)
        for row in result["comparisons"]:
            self.assertEqual(row["price_effect_usd"], Fraction("0.75"))
            self.assertEqual(row["cta_minus_r87_usd"], row["rate_effect_usd"]
                             + row["r87_precision_residual_usd"] + row["price_effect_usd"])
        self.assertEqual(result["positions"][0]["cta_change_usd"], Fraction("52.75"))

    def test_missing_model_rate_preserves_stock_only_price_effect(self):
        case = next(case for case in self.cases if case.key == self.nee)
        missing = replace(case, nominal_rate=None, cta_cents=case.candidate_cents + 1)
        result = study([missing], self.calendars)
        row = result["positions"][0]
        self.assertEqual(row["cta_price_effect_usd"], 1)
        self.assertIsNone(row["cta_change_usd"])
        self.assertIsNone(result["comparisons"][0]["rate_effect_usd"])

    def test_first_signal_inclusive_and_cash_error(self):
        row = self.positions[self.nee]
        self.assertEqual((row["paid_close"], row["available_open"]), ("2019-06-17", "2019-06-18"))
        self.assertEqual((row["next_signal"], row["at_next_signal_usd"]), ("2019-05-31", 0))
        self.assertEqual((row["immediate_error_at_next_signal_usd"], row["hold_at_next_signal_usd"]), (125, 0))
        same_day = self.positions[self.o_exit]
        self.assertEqual((same_day["next_signal"], same_day["at_next_signal_usd"]), ("2021-06-30", 0))
        self.assertEqual(same_day["immediate_error_at_next_signal_usd"], Fraction("23.55"))
        self.assertEqual((self.summary["first_signal_zero"], self.summary["first_signal_unknown"],
                          self.summary["first_signal_none"]), (12, 3, 5))

    def test_paid_at_signal_close_is_not_available_on_that_signal(self):
        claim = project_claim(self.calendars["2019"], "2019-05-31", Fraction("1.25"), "2019-05-31")
        self.assertEqual((claim["paid_close"], claim["available_open"]), ("2019-05-31", "2019-06-03"))
        self.assertEqual((claim["next_signal"], claim["at_next_signal_usd"]), ("2019-05-31", 0))
        self.assertEqual((claim["event_cash_open_usd"], claim["event_cash_close_usd"]), (0, 125))
        self.assertEqual((claim["immediate_error_on_event_usd"], claim["immediate_error_vs_event_close_usd"]), (125, 0))
        self.assertEqual((claim["plan_right_days"], claim["plan_usd_days"]), (0, 0))
        monday = next(row for row in claim["timeline"] if row["calendar_date"] == "2019-06-03")
        self.assertEqual(monday["plan_cash_open_usd"], 125)

    def test_non_trading_pay_maps_to_trading_close_then_open(self):
        claim = project_claim(self.calendars["2019"], "2019-05-31", Fraction("1.25"), "2019-06-01")
        self.assertEqual((claim["paid_close"], claim["available_open"]), ("2019-06-03", "2019-06-04"))
        self.assertEqual((claim["plan_right_days"], claim["plan_usd_days"]), (3, 375))
        by_date = {row["calendar_date"]: row for row in claim["timeline"]}
        self.assertEqual((by_date["2019-06-01"]["plan_right_usd"], by_date["2019-06-01"]["plan_cash_open_usd"]),
                         (125, None))
        self.assertEqual((by_date["2019-06-03"]["plan_cash_close_usd"], by_date["2019-06-03"]["plan_cash_open_usd"]),
                         (125, 0))

    def test_year_end_payment_and_explicit_outside_are_distinct(self):
        calendar = self.calendars["2019"]
        end = project_claim(calendar, "2019-12-13", Fraction("1.0125"), "2019-12-31")
        outside = project_claim(calendar, "2019-12-13", Fraction("1.0125"), OUTSIDE)
        self.assertEqual((end["paid_close"], end["available_open"], end["next_signal"]),
                         ("2019-12-31", OUTSIDE, NO_DECISION))
        self.assertEqual((end["plan_right_days"], end["timeline"][-1]["plan_cash_open_usd"]), (18, 0))
        self.assertEqual((outside["plan_right_days"], outside["plan_usd_days"]), (19, Fraction("1923.75")))
        self.assertEqual(outside["plan_usd_days"], outside["hold_usd_days"])
        self.assertEqual(outside["timeline"][-1]["plan_cash_close_usd"], 0)

    def test_amount_days_and_conservation_on_each_year(self):
        totals = {key_for(row): row for row in self.results["amount_days"]}
        timeline = {}
        for row in self.results["calendar"]:
            timeline.setdefault(key_for(row), []).append(row)
        self.assertEqual(len(self.results["calendar"]), 3060)
        self.assertEqual(len(timeline), 20)
        for key, rows in timeline.items():
            right = totals[key]["right_usd"]
            self.assertEqual((rows[0]["calendar_date"], rows[-1]["calendar_date"]), (key[2], f"{key[0]}-12-31"))
            if right is None:
                self.assertTrue(all(row["plan_right_usd"] is None for row in rows))
                self.assertIsNone(totals[key]["plan_usd_days"])
                continue
            self.assertEqual(totals[key]["plan_usd_days"], sum(row["plan_right_usd"] for row in rows))
            self.assertEqual(totals[key]["hold_usd_days"], right * len(rows))
            for row in rows:
                self.assertEqual(row["plan_right_usd"] + row["plan_cash_close_usd"], right)
                self.assertEqual(row["hold_right_usd"] + row["hold_cash_close_usd"], right)
                if row["trading"]:
                    self.assertLessEqual(row["plan_cash_open_usd"], row["plan_cash_close_usd"])
        self.assertEqual((totals[self.nee]["plan_usd_days"], totals[self.nee]["hold_usd_days"]), (2125, 26875))

    def test_all_subsequent_signal_cash_rows_and_exit_right(self):
        self.assertEqual((self.summary["signal_rows"], self.summary["at_signal_plan_above_hold"],
                          self.summary["immediate_error_signal_rows"]), (91, 54, 12))
        self.assertEqual(self.summary["max_immediate_error_at_signal_usd"], 125)
        june = next(row for row in self.results["signal_cash"]
                    if key_for(row) == self.nee and row["decision_date"] == "2019-06-28")
        self.assertEqual((june["plan_cash_open_usd"], june["hold_cash_open_usd"], june["immediate_minus_plan_usd"]),
                         (125, 0, 0))
        exits = self.results["exits"]
        self.assertEqual(len(exits), 3)
        feb = next(row for row in exits if row["date"] == "2019-02-27")
        self.assertEqual((feb["new_right_if_out_before_event_usd"], feb["right_if_held_on_event_then_sold_usd"],
                          feb["plan_cash_at_next_signal_usd"], feb["actual_exit"]), (0, 125, 0, UNKNOWN))

    def test_unknown_payment_is_not_outside_and_missing_amount_is_not_zero(self):
        calendar = self.calendars["2019"]
        missing = project_claim(calendar, "2019-02-13", Fraction("0.91"), "")
        self.assertEqual((missing["paid_close"], missing["available_open"]), (UNKNOWN, UNKNOWN))
        self.assertEqual(missing["right_usd"], 91)
        self.assertEqual(missing["event_cash_open_usd"], 0)
        self.assertIsNone(missing["plan_usd_days"])
        self.assertIsNone(missing["at_next_signal_usd"])
        no_rate = project_claim(calendar, "2019-02-13", None, "2019-03-01")
        self.assertIsNone(no_rate["at_next_signal_usd"])
        self.assertIsNone(no_rate["right_usd"])
        self.assertEqual(amount("0", "test"), 0)
        self.assertIsNone(amount("", "test"))

    def test_rate_conflict_keeps_r86_rate_but_r88_unknown(self):
        key = ("2021", "2021-11-30", "2021-12-09", "CUSIP.69351T106")
        priority = indexed(read_rows(ROOT, HQ / "r86/acceptance/output/priority.csv"))
        joint = indexed(read_rows(ROOT, HQ / "r87/acceptance/output/joint.csv"))
        reference = indexed(read_rows(ROOT, R88 / "shared/reference.csv"))
        overlap = indexed(read_rows(ROOT, HQ / "r85/acceptance/output/overlap.csv"))
        case = make_case(key, priority[key], joint[key], dict(reference[key], model_rate_usd="0.416"), overlap[key])
        self.assertEqual(case.prior_r86_rate, Fraction("0.415"))
        self.assertIsNone(case.nominal_rate)
        self.assertEqual(case.rate_reason, "CONFLICT_WITH_R86")

    def test_published_probes(self):
        rows = {row["probe"]: row for row in probes(self.calendars)}
        self.assertEqual(rows["BEFORE_EVENT"]["status"], "STOP")
        self.assertEqual(rows["UNKNOWN_PAY"]["status"], UNKNOWN)
        self.assertEqual(rows["UNKNOWN_RATE"]["status"], UNKNOWN)
        self.assertEqual(rows["EQUAL_TO_SIGNAL"]["at_next_signal_usd"], 0)

    def test_hash_changes_and_duplicate_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / R88).mkdir(parents=True)
            (root / R88 / "sol_2.sha256").write_text(f"{'0' * 64}  proof.csv\n", encoding="utf-8")
            with self.assertRaises(Refusal) as missing:
                verify_inputs(root)
            self.assertEqual(missing.exception.status, UNKNOWN)
            (root / "proof.csv").write_text("different\n", encoding="utf-8")
            with self.assertRaises(Refusal) as conflict:
                verify_inputs(root)
            self.assertEqual(conflict.exception.status, "STOP")
        row = dict(zip(KEY, self.nee, strict=True))
        with self.assertRaises(Refusal) as duplicate:
            indexed([row, row])
        self.assertEqual(duplicate.exception.status, "STOP")


if __name__ == "__main__":
    unittest.main()
