from fractions import Fraction
from pathlib import Path
from unittest import TestCase

from audit import _read, audit, validate_register
from run import _joint_bounds, summarize


ROOT = Path(__file__).resolve().parents[5]


class ReportTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.evidence, r68, windows, cls.daily, cls.verified = audit(ROOT)
        cls.r68 = {(r["symbol"], r["ex"], r["model"]): r for r in r68}
        cls.r79 = {(r["symbol"], r["ex"], r["model"]): r for r in windows}
        joint = _joint_bounds(cls.evidence, windows)
        cls.joint = {(r["symbol"], r["ex"]): r for r in joint}
        cls.summary = summarize(cls.evidence, r68, windows, cls.daily, cls.verified, joint)

    def test_coverage_counts_without_joining_years(self):
        self.assertEqual(self.summary["r79"]["checked_book_closes"], 2280)
        self.assertEqual(self.summary["r79"]["checked_book_signal_counts"], 108)
        self.assertEqual([self.verified[year]["book_closes"] for year in (2019, 2020, 2021)],
                         [759, 762, 759])
        self.assertEqual(self.summary["r79"]["observed_daily_window_rows"], 138)

    def test_t_uses_origination_quantity_in_the_correct_version(self):
        self.assertEqual([self.r68["T", "2020-10-08", m]["quantity_at_ex"] for m in "HBM"],
                         [166, 208, 167])
        t79 = [self.r79["T", "2020-10-08", m] for m in "HBM"]
        self.assertEqual([r["quantity_before_ex_trade"] for r in t79], [166, 212, 168])
        self.assertEqual([r["quantity_after_trade_on_pay_session"] for r in t79], [417, 391, 417])
        self.assertEqual([r["historical_usd"] for r in t79],
                         list(map(Fraction, ("86.32", "110.24", "87.36"))))
        self.assertTrue(all(r["compatibility"] == "COMPATIBLE" for r in t79))
        self.assertEqual(self.joint["T", "2020-10-08"]["upper_usd_per_share"],
                         Fraction(33241, 33600))
        self.assertEqual(self.evidence[3, "2020-10-08"]["s04_terms_check"], "UNKNOWN")
        self.assertEqual(self.evidence[3, "2020-10-08"]["status"], "CANDIDATE_ONLY")
        self.assertEqual(self.evidence[3, "2020-10-08"]["admission"], "NOT_GRANTED")
        self.assertEqual(self.evidence[3, "2020-10-08"]["ex_scope"], "OTHER_VENUE_SAME_ISIN")

    def test_due_date_excluded_even_when_lower_than_candidate(self):
        r = self.r79["T", "2020-10-08", "B"]
        self.assertEqual(r["expected_observations"], 17)
        self.assertEqual(r["window_end_inclusive"], "2020-10-30")
        self.assertEqual(r["first_session_on_or_after_due"], "2020-11-02")
        self.assertLess(r["aggregate_on_pay_session_usd_excluded"], r["historical_usd"])
        self.assertFalse(any(row["issue"] == 3 and row["date"] >= "2020-11-02"
                             for row in self.daily))

    def test_mrk_june_binding_cap_is_not_identification_and_payment_uses_old_shares(self):
        a = self.r68["MRK", "2020-06-12", "B"]
        self.assertEqual(a["quantity_before_trading_on_paid_date"], 0)
        self.assertEqual(a["recorded_paid_usd"], Fraction("84.18"))
        w = self.r79["MRK", "2020-06-12", "B"]
        self.assertEqual(w["expected_observations"], 16)
        self.assertEqual(w["window_end_inclusive"], "2020-07-06")
        self.assertEqual(w["upper_rate_usd_per_share"], Fraction("0.61"))
        self.assertEqual(w["lower_rate_usd_per_share"], 0)
        self.assertEqual(w["first_minimum_day"], "2020-06-19")
        self.assertEqual(w["min_other_claims_at_candidate_usd"], 0)

    def test_mrk_december_is_censored_separately_by_book(self):
        a = self.r68["MRK", "2020-12-14", "H"]
        w = self.r79["MRK", "2020-12-14", "H"]
        self.assertEqual(a["quantity_at_ex"], 137)
        self.assertEqual(a["right_outstanding_at_r68_end_usd"], Fraction("89.05"))
        self.assertEqual(w["quantity_before_ex_trade"], 138)
        self.assertEqual(w["historical_usd"], Fraction("89.70"))
        self.assertEqual(w["expected_observations"], 13)
        self.assertEqual(w["window_end_inclusive"], "2020-12-31")
        self.assertEqual(w["quantity_before_trade_on_pay_session"], "")
        self.assertEqual(self.joint["MRK", "2020-12-14"]["upper_usd_per_share"], Fraction(5613, 5720))
        self.assertFalse(any(row["year"] != 2020 for row in self.daily))

    def test_absence_in_r68_is_not_the_conditional_zero_in_r79(self):
        a = self.r68["MRK", "2020-06-12", "M"]
        w = self.r79["MRK", "2020-06-12", "M"]
        self.assertEqual(a["record_status"], "NO_EARNED_ROW")
        self.assertIsNone(a["quantity_at_ex"])
        self.assertEqual(w["quantity_before_ex_trade"], 0)
        self.assertEqual(w["compatibility"], "ZERO_QUANTITY")
        self.assertEqual(self.summary["FE_strict_transition"], "STOP")
        self.assertEqual(self.summary["actual_broker_credit_and_cash_availability"], "UNKNOWN")

    def test_missing_position_row_in_pinned_register_cannot_turn_into_zero(self):
        shared = ROOT / "research/hq_reviews/r118/shared"
        positions = _read(shared / "positions.csv")
        filtered = [r for r in positions if (r["year"], r["date"], r["issue"]) !=
                    ("2020", "2020-10-08", "3")]
        self.assertEqual(len(positions) - len(filtered), 1)
        with self.assertRaisesRegex(ValueError, "REGISTER_RECONCILIATION_FAILED"):
            validate_register(filtered, _read(shared / "books.csv"))
