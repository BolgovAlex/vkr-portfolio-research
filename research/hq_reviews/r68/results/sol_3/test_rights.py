"""Авторские проверки годового реестра, дат, чувствительности и пропусков"""

import json
import unittest
from copy import deepcopy
from fractions import Fraction as F

from run import HERE, inputs, pins, rights, verified_summary

ROOT = HERE.parents[4]


class PinnedData(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.frozen = inputs(ROOT)
        cls.result = rights.analyze(*cls.frozen)
        cls.t = cls.result["tables"]

    def test_pins_coverage_and_zero_rows(self):
        self.assertEqual(len(pins(ROOT)), 64)
        self.assertEqual((self.result["status"], self.result["issues"]), ("OK", []))
        q = verified_summary(self.t)
        self.assertEqual((q["earned"], q["paid"], q["earned_zero"], q["paid_zero"], q["checked_closes"]), (420, 379, 311, 276, 756))
        self.assertEqual(len(json.loads(json.dumps(self.result))["tables"]["rights"]), 423)
        zero_gaps = [r for r in self.t["rights"] if not r["earned_row"]]
        self.assertEqual(len(zero_gaps), 3)
        self.assertEqual({(r["model"], r["origin"]) for r in zero_gaps},
                         {("H", "2020-06-12"), ("M", "2020-06-12"), ("B", "2020-12-14")})
        self.assertTrue(all(r["quantity_at_origin"] == 0 and r["outcome"] == "NO_EARN_WITH_ZERO_POSITION" for r in zero_gaps))

    def test_independent_daily_cash_rights_and_weighted_exposure(self):
        for row in self.t["daily_rights_check"]:
            self.assertEqual(row["check"], "OK")
            self.assertEqual(row["opening_right_micro"] + row["earned_from_records_micro"] - row["paid_from_records_micro"],
                             row["saved_close_rights_micro"])
            self.assertEqual(row["independent_open_sum_micro"], row["saved_close_rights_micro"])
        b = {r["model"]: r for r in self.t["books"]}
        sums = {"B": (1_417_415_000, 1_417_415_000, 0, 21_475_372_500), "H": (1_909_260_000, 1_750_470_000, 158_790_000, 29_285_212_500),
                "M": (1_771_520_000, 1_606_630_000, 164_890_000, 27_139_762_500)}
        for m, (accrued, paid, left, waits) in sums.items():
            r = b[m]
            self.assertEqual((r["accrued_micro"], r["paid_micro"], r["open_micro"], r["usd_wait_micro_closes"]),
                             (accrued, paid, left, waits))
            self.assertEqual(F(r["avg_pending_micro"]), F(waits, 252))

    def test_sale_and_payment_are_two_phases_with_distinct_quantities(self):
        r = next(r for r in self.t["rights"] if (r["model"], r["origin"], r["security_id"]) ==
                 ("B", "2020-06-12", "CUSIP.58933Y105"))
        self.assertEqual((r["quantity_at_origin"], r["quantity_before_payment"], r["claim_micro"]), (138, 0, 84_180_000))
        self.assertEqual((r["full_sale_before_or_at_payment"], r["sale_release_open"], r["paid_close"], r["first_model_open"]),
                         ("2020-07-01", "2020-07-07", "2020-07-07", "2020-07-08"))
        self.assertEqual(r["actual_spendability"], rights.U)

    def test_terminal_open_and_after_window_are_preserved(self):
        self.assertEqual(len(self.t["open_rights"]), 6)
        self.assertTrue(all(r["planned"] > "2020-12-30" and r["paid_close"] == rights.U and r["credited_micro"] == 0
                            and r["first_model_open"] == "OUTSIDE_WINDOW" for r in self.t["open_rights"]))
        late = {r["model"]: r for r in self.t["scenario_uses"] if r["origin"] == "2020-12-14"}
        self.assertEqual({m: (r["open_micro"], r["conditional_plan"]) for m, r in late.items()},
                         {"B": (0, "2021-01-08"), "H": (89_050_000, "2021-01-08"), "M": (92_950_000, "2021-01-08")})
        payouts_on_final = [r for r in self.t["rights"] if r["paid_close"] == "2020-12-30"]
        self.assertTrue(payouts_on_final)
        self.assertTrue(all(r["first_model_open"] == "OUTSIDE_WINDOW" for r in payouts_on_final))

    def test_six_positive_uses_and_one_shared_rate_each(self):
        cs = self.t["scenario_uses"]
        self.assertEqual(sum(r["depends_on_scenario"] for r in cs), 6)
        for day, rate in (("2020-06-12", "610000"), ("2020-10-08", "520000"), ("2020-12-14", "650000")):
            rows = [r for r in cs if r["origin"] == day]
            self.assertEqual({r["model"] for r in rows}, {"B", "H", "M"})
            self.assertEqual({r["conditional_rate_micro_per_share"] for r in rows}, {rate})
            self.assertTrue(all(r["claim_micro"] == int(rate) * r["quantity_at_origin"] for r in rows))

    def test_two_regimes_witnesses_and_no_annual_sign_switch(self):
        expected = {
            "B-M": (-354_105_000, 12_550_000, -366_655_000, -341_555_000, -552_555_000, -155_655_000),
            "B-H": (-491_845_000, 16_970_000, -508_815_000, -474_875_000, -686_915_000, -296_775_000),
            "H-M": (137_740_000, -4_420_000, 133_320_000, 142_160_000, 133_320_000, 142_160_000),
        }
        for r in self.t["pairs"]:
            keys = ("accrued_gap_micro", "scenario_accrued_gap_micro", "common_lo_micro", "common_hi_micro",
                    "independent_lo_micro", "independent_hi_micro")
            self.assertEqual(tuple(r[k] for k in keys), expected[r["pair"]])
            slopes = tuple(map(int, r["coefficients_micro"].split()))
            for regime in ("common", "independent"):
                self.assertEqual((r[f"{regime}_status"], r[f"{regime}_zero_multipliers"]), ("NO", "NONE"))
                for witness, endpoint in (("min", "lo"), ("max", "hi")):
                    weights = tuple(map(F, r[f"{regime}_{witness}_multipliers"].split()))
                    self.assertTrue(all(0 <= v <= 2 for v in weights))
                    self.assertEqual(rights.value_at(r["excluding_scenario_accrued_gap_micro"], slopes, weights),
                                     r[f"{regime}_{endpoint}_micro"])

    def test_monthly_sign_and_absolute_timing_errors(self):
        e = {"B-M": (-189_215_000, 164_890_000, 204_340_000, "2020-12"),
             "B-H": (-333_055_000, 158_790_000, 185_305_000, "2020-12"),
             "H-M": (143_840_000, 6_100_000, 76_425_000, "2020-08")}
        for r in self.t["pairs"]:
            self.assertEqual((r["paid_gap_micro"], r["timing_error_micro"], r["max_abs_month_error_micro"], r["max_error_month"]),
                             e[r["pair"]])
            self.assertEqual(len(r["months_with_strict_flip"].split()), 6)
            self.assertEqual((r["year_sign_change"], r["months_with_zero_under_one_rule"]), ("SAME_SIGN", "2020-01"))
        self.assertEqual(len(self.t["months"]), 36)
        for r in self.t["months"]:
            self.assertEqual(r["paid_gap_micro"] - r["accrued_gap_micro"], r["opening_right_gap_micro"] - r["closing_right_gap_micro"])


class BadInputs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = inputs(ROOT)

    def copied(self):
        return deepcopy(self.source)

    def test_missing_payout_preserves_other_rights_and_marks_missing_output(self):
        altered = self.copied()
        altered[3] = [r for r in altered[3] if (r["model"], r["date"], r["kind"], r["security_id"], r["origin"]) !=
                      ("B", "2020-07-07", "paid", "CUSIP.58933Y105", "2020-06-12")]
        result = rights.analyze(*altered)
        self.assertEqual((result["status"], result["issues"][0]["reason"]), (rights.U, "DUE_PAYOUT_RECORD_MISSING"))
        key = next(r for r in result["tables"]["rights"] if (r["model"], r["security_id"], r["origin"]) ==
                   ("B", "CUSIP.58933Y105", "2020-06-12"))
        self.assertEqual((key["claim_micro"], key["credited_micro"], key["first_model_open"], key["outcome"]),
                         (84_180_000, rights.U, rights.U, "PAYOUT_RECORD_UNKNOWN"))
        row = next(r for r in result["tables"]["pairs"] if r["pair"] == "B-M")
        self.assertEqual(row["accrued_gap_micro"], -354_105_000)

    def test_duplicate_payment_and_wrong_payment_quantity_fail_closed(self):
        for mode, reason in (("duplicate", "DUPLICATE_KEY"), ("quantity", "EVENT_PRIOR_AND_LOTS_MISMATCH")):
            altered = self.copied()
            pay = next(r for r in altered[3] if r["kind"] == "paid")
            if mode == "duplicate":
                altered[3].append(pay.copy())
            else:
                pay["prior"] = str(int(pay["prior"]) + 1)
            r = rights.analyze(*altered)
            self.assertEqual((r["status"], r["issues"][0]["reason"]), ("STOP", reason))

    def test_ledger_corruption_is_detected_before_using_wrong_event(self):
        altered = self.copied()
        claim = next(r for r in altered[3] if (r["model"], r["kind"], r["security_id"], r["origin"]) ==
                     ("B", "paid", "CUSIP.58933Y105", "2020-06-12"))
        claim["amount_micro"] = "84180001"
        r = rights.analyze(*altered)
        self.assertEqual((r["status"], r["issues"][0]["reason"]), ("STOP", "PAYOUT_AMOUNT_OR_DATE_CONFLICT"))

    def test_missing_case_with_known_holding_cannot_be_zeroed(self):
        altered = self.copied()
        altered[4]["uses"] = altered[4]["uses"][1:]
        r = rights.analyze(*altered)
        self.assertEqual((r["status"], r["issues"][0]["reason"]), (rights.U, "POSITIVE_DEPENDENCY_NOT_DOCUMENTED"))
        self.assertEqual(len(r["tables"]["daily_rights_check"]), 756)

    def test_given_scenario_amount_is_checked_to_exact_micro_unit(self):
        altered = self.copied()
        altered[4]["uses"][0]["claim_micro"] += 1
        r = rights.analyze(*altered)
        self.assertEqual((r["status"], r["issues"][0]["reason"]), ("STOP", "CONDITIONAL_USE_AND_LEDGER_MISMATCH"))


class MathematicalCases(unittest.TestCase):
    def test_touch_with_common_multiplier_but_strict_cross_with_varied_sizes(self):
        base, d = -2, (3, -2, 0)
        a = rights.describe_interval(base, d, "COMMON")
        self.assertEqual((a["lo_micro"], a["hi_micro"], a["status"], a["zero_multipliers"]), (-2, 0, "TOUCH", "2 2 2"))
        b = rights.describe_interval(base, d, "INDEPENDENT")
        self.assertEqual((b["lo_micro"], b["hi_micro"], b["status"], b["zero_radius_fraction"]), (-6, 4, "CROSS", "1/5"))
        self.assertEqual(rights.value_at(base, d, tuple(map(F, b["zero_multipliers"].split()))), 0)

    def test_zeros_and_signed_effect_cancellation(self):
        a = rights.describe_interval(1, (2, -2, 0), "COMMON")
        self.assertEqual((a["status"], a["lo_micro"], a["hi_micro"], a["zero_location"]), ("NO", 1, 1, "NONE"))
        b = rights.describe_interval(1, (2, -2, 0), "INDEPENDENT")
        self.assertEqual((b["status"], b["lo_micro"], b["hi_micro"]), ("CROSS", -3, 5))
        c = rights.describe_interval(0, (0, 0, 0), "COMMON")
        self.assertEqual((c["status"], c["zero_location"], c["zero_multipliers"]), ("TOUCH", "ALL", "1 1 1"))

    def test_weekend_plan_and_lack_of_future_session(self):
        days = ["2020-02-28", "2020-03-02", "2020-03-03"]
        self.assertEqual(rights.expected_close(days, "2020-03-01"), "2020-03-02")
        self.assertIsNone(rights.expected_close(days, "2020-03-04"))


if __name__ == "__main__":
    unittest.main()
