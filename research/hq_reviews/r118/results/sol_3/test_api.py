from fractions import Fraction
from unittest import TestCase

from api import claim
from audit import rate_bound


def term(**changes):
    return {
        "issue": "249", "ex": "2020-06-12",
        "gross_per_historical_share": "0.61", "provider_raw_usd": "0.582061",
        "status": "CANDIDATE_ONLY", "admission": "NOT_GRANTED",
    } | changes


class ClaimTests(TestCase):
    def test_exact_scale_comparison_preserves_candidate_status(self):
        row = term()
        self.assertEqual(claim(138, row), {
            "historical_usd": Fraction("84.18"),
            "raw_usd": Fraction("80.324418"),
            "difference_usd": Fraction("3.855582"),
            "status": "CANDIDATE_ONLY",
        })
        self.assertEqual(row, term())

    def test_unknown_raw_leaves_historical_amount_known(self):
        result = claim(138, term(provider_raw_usd="UNKNOWN"))
        self.assertEqual(result["historical_usd"], Fraction("84.18"))
        self.assertIsNone(result["raw_usd"])
        self.assertIsNone(result["difference_usd"])
        self.assertEqual(result["status"], "CANDIDATE_ONLY")

    def test_zero_quantity_proves_zero_amount_not_a_rate(self):
        self.assertEqual(claim(0, term(provider_raw_usd="", gross_per_historical_share="")), {
            "historical_usd": 0, "raw_usd": 0, "difference_usd": 0,
            "status": "CANDIDATE_ONLY",
        })

    def test_invalid_key_type_and_values_raise(self):
        for quantity, row in (
            (True, term()), (-1, term()), (138.0, term()), (None, term()),
            (1, term(issue="0")), (1, term(ex="2020-06-31")),
            (1, term(provider_raw_usd="1/0")), (1, term(gross_per_historical_share="-1")),
            (1, term(status="")), (1, term(provider_raw_usd=None)),
        ):
            with self.subTest(quantity=quantity, row=row):
                with self.assertRaises(ValueError):
                    claim(quantity, row)


class BoundTests(TestCase):
    def test_tight_upper_rate_has_an_attaining_residual(self):
        amounts = [("2020-06-12", 8), ("2020-06-15", 7), ("2020-06-16", 9)]
        rate = Fraction(7, 3)
        check = rate_bound(3, rate, amounts)
        self.assertEqual(check["upper_rate_usd_per_share"], rate)
        self.assertEqual(check["first_minimum_day"], "2020-06-15")
        self.assertEqual(check["compatibility"], "COMPATIBLE")
        self.assertEqual([cash - 3 * rate for _, cash in amounts], [1, 0, 2])
        self.assertEqual(rate_bound(3, rate + Fraction(1, 100), amounts)["compatibility"],
                         "INCOMPATIBLE")
        self.assertEqual(rate_bound(3, 0, amounts)["compatibility"], "COMPATIBLE")

    def test_missing_close_cannot_supply_a_full_compatibility_result(self):
        data = [("2020-06-12", None), ("2020-06-15", 3)]
        self.assertEqual(rate_bound(2, 1, data)["compatibility"], "UNKNOWN")
        self.assertEqual(rate_bound(2, 1, data)["upper_rate_usd_per_share"], Fraction(3, 2))
        self.assertEqual(rate_bound(2, 2, data)["compatibility"], "INCOMPATIBLE")

    def test_zero_quantity_sets_no_rate_cap_even_at_zero_aggregate(self):
        result = rate_bound(0, 1, [("2020-06-12", 0)])
        self.assertEqual(result["compatibility"], "ZERO_QUANTITY")
        self.assertEqual(result["upper_rate_usd_per_share"], "")
