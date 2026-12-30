from fractions import Fraction
from pathlib import Path
from unittest import TestCase

from audit import audit
from run import summarize


SHARED = Path(__file__).resolve().parents[2] / "shared"


class ReportTests(TestCase):
    @classmethod
    def setUpClass(cls):
        rates, priority, cls.reasons, calendars = audit(SHARED)
        fields = ("years", "population", "scenario", "horizon", "price_class")
        cls.rates = {tuple(row[k] for k in fields): row for row in rates}
        cls.priority = {tuple(row[k] for k in fields): row for row in priority}
        cls.calendars = {(r["years"], r["population"]): r for r in calendars}
        cls.summary = summarize(rates, priority, calendars)

    def test_four_plans_keep_train_current_and_common_separate(self):
        self.assertEqual((len(self.rates), len(self.priority), len(self.calendars)), (432, 288, 12))
        self.assertEqual(self.calendars[25, "train"]["months"], 359)
        self.assertEqual(self.calendars[50, "train"]["first_month"], "1972-10")
        self.assertEqual(self.calendars[50, "current"]["months"], 540)
        self.assertEqual(self.calendars[50, "common"]["months"], 530)
        self.assertEqual(self.rates[50, "current", "Q", 12, "nonpositive"]["full_total"], 3851)
        self.assertEqual(self.rates[50, "common", "Q", 12, "nonpositive"]["full_total"], 3849)

    def test_train_25_exact_late_success_and_full_calendar_denominator(self):
        p = self.rates[25, "train", "P", 12, "nonpositive"]
        q = self.rates[25, "train", "Q", 12, "nonpositive"]
        self.assertEqual((p["total"], p["no"], p["censored"]), (7145, 6560, 120))
        self.assertEqual((p["late_starts"], p["late_returned"]), (124, 4))
        self.assertEqual(p["full_returned"], 461)
        self.assertEqual(p["full_no_share"], Fraction(6560, 7021))
        self.assertEqual(p["eventual_no_upper_share"], Fraction(6680, 7145))
        self.assertEqual(q["full_no_share"], Fraction(6535, 6640))

    def test_absence_dominates_but_has_no_cash_or_event_meaning(self):
        for scenario in ("P", "Q"):
            for h in (1, 12):
                self.assertEqual(self.priority[25, "train", scenario, h, "absent"]["confirmed_no_rank"], 1)
        reasons = [row for row in self.reasons
                   if (row["years"], row["population"], row["scenario"], row["price_class"]) ==
                   (25, "train", "P", "absent")]
        self.assertEqual([(row["end_ret"], row["pairs"]) for row in reasons], [("absent", 6134)])
        self.assertEqual(self.summary["absent_rank_first_with_h1_or_h12"], 48)
        self.assertEqual(self.summary["absent_first_even_with_censoring"], 48)
        self.assertFalse(self.summary["absent_returned_in_any_reported_group"])
        self.assertEqual(self.summary["event_type_and_economic_outcome"], "UNKNOWN")
        self.assertEqual(self.summary["rights_amount_and_broker_cash"], "UNKNOWN")
        self.assertEqual(self.summary["market_execution"], "STOP")

    def test_positive_is_control_and_zero_is_empty_not_zero_percent(self):
        positive = self.rates[25, "train", "P", 12, "positive"]
        self.assertEqual(positive["observation"], "NEXT_MARK")
        self.assertEqual(positive["full_no_share"], Fraction(130, 5550))
        zero = self.rates[25, "train", "Q", 12, "zero"]
        self.assertEqual(zero["total"], 0)
        self.assertIsNone(zero["full_no_share"])
