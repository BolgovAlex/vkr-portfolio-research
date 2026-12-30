from fractions import Fraction
from unittest import TestCase

from api import absence
from audit import _rate_row, calendar_outcomes


def follow(first, n, h=3, **changes):
    return dict(years="25", population="train", target="price", end_price="quote", q="1",
                horizon=str(h), first=str(first), n=str(n)) | changes


class AbsenceTests(TestCase):
    def test_partition_keeps_confirmed_no_distinct_from_censoring(self):
        rows = [follow("NO", 5), follow("CENSORED", 13), follow(1, 2), follow(3, 7)]
        self.assertEqual(absence(rows), dict(total=27, returned=9, no=5, censored=13))

    def test_empty_group_returns_four_integer_zeros(self):
        self.assertEqual(absence([]), dict(total=0, returned=0, no=0, censored=0))

    def test_invalid_or_mixed_follow_rows_raise(self):
        for rows in (
            [follow("YES", 1)], [follow(0, 1)], [follow(4, 1)],
            [follow("CENSORED", "-2")], [follow(1, "1.5")], [follow(1, 1) | {"n": None}],
            [follow("NO", 1, target="p9")], [follow("NO", 1, h=2)],
            [follow(1, 1, h=1), follow(1, 1, h=3)],
            [follow("NO", 1), follow("NO", 1, population="current")],
        ):
            with self.subTest(rows=rows):
                with self.assertRaises(ValueError):
                    absence(rows)


class CalendarTests(TestCase):
    def test_late_early_success_is_removed_from_complete_window(self):
        rows = [follow(1, 2), follow("NO", 1), follow("CENSORED", 2)]
        # Два старта полные, два имеют один следующий месяц, один на границе
        stats = calendar_outcomes(rows, {6: 2, 8: 2, 9: 1}, 3, last=9)
        self.assertEqual(
            [stats[k] for k in ("late_starts", "late_returned", "full_total", "full_returned")],
            [3, 1, 2, 1],
        )
        result = _rate_row(stats)
        self.assertEqual(result["eventual_no_lower_share"], Fraction(1, 5))
        self.assertEqual(result["eventual_no_upper_share"], Fraction(3, 5))
        self.assertEqual(result["full_no_share"], Fraction(1, 2))

    def test_right_boundary_at_one_month_must_be_censored(self):
        rows = [follow(1, 1, h=1), follow("CENSORED", 1, h=1)]
        stats = calendar_outcomes(rows, {8: 1, 9: 1}, 1, last=9)
        self.assertEqual(stats["late_returned"], 0)
        self.assertEqual(stats["full_total"], 1)
        with self.assertRaisesRegex(ValueError, "FOLLOW_LATE_OUTCOME_CONFLICT"):
            calendar_outcomes([follow("NO", 1, h=1), follow(1, 1, h=1)], {8: 1, 9: 1}, 1, last=9)

    def test_late_success_cannot_have_lag_longer_than_observation(self):
        rows = [follow(2, 1), follow("NO", 1)]
        with self.assertRaisesRegex(ValueError, "FOLLOW_LATE_OUTCOME_CONFLICT"):
            calendar_outcomes(rows, {6: 1, 8: 1}, 3, last=9)

    def test_completeness_without_observed_return_has_zero_denominator_when_all_late(self):
        stats = calendar_outcomes([follow("CENSORED", 2)], {8: 1, 9: 1}, 3, last=9)
        result = _rate_row(stats)
        self.assertIsNone(result["full_no_share"])
        self.assertEqual(result["eventual_no_lower_share"], 0)
        self.assertEqual(result["eventual_no_upper_share"], 1)

    def test_censor_cannot_be_substituted_for_full_no(self):
        with self.assertRaisesRegex(ValueError, "FOLLOW_LATE_OUTCOME_CONFLICT"):
            calendar_outcomes([follow("CENSORED", 2)], {6: 1, 9: 1}, 3, last=9)

    def test_denominator_mismatch_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "FOLLOW_DENOMINATOR_MISMATCH"):
            calendar_outcomes([follow("NO", 2)], {6: 1}, 3, last=9)
