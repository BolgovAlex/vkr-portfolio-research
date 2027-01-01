"""Годовое разложение, переход в деньги и граница полугодия"""

from dataclasses import replace
from fractions import Fraction as Q
from math import prod
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r178 import feed
from r178.results.sol_3.api import participation, study


def leg(book, year, ready, active, opening, closing, fees, exits):
    return feed.Leg(
        book=book, start=f"{year - 1}-12-31", end=f"{year}-12-31", months=12,
        opening=Q(opening), closing=Q(closing), ready=ready, active=active,
        substitutions=0, fees=Q(fees), exits=Q(exits), phase="STRICT",
    )


class ParticipationTests(unittest.TestCase):
    def test_partition_and_exact_product_on_all_published_cases(self):
        result = study()
        source = list(feed.cases())
        cases = result["cases"]
        self.assertEqual([(case["pair"], case["horizon"]) for case in cases],
                         [(pair, horizon) for pair, horizon, _ in source])
        for case, (pair, horizon, series) in zip(cases, source, strict=True):
            with self.subTest(pair=pair, horizon=horizon):
                groups = case["result"].values()
                self.assertEqual(case["phase"], "FLAT" if horizon == 300 else "STRICT")
                self.assertEqual(sum(row["months"] for row in groups), horizon)
                self.assertEqual(sum(row["ready"] for row in groups), horizon - 65)
                ratio = prod(
                    Q(*row["ratio"]) for row in groups if row["ratio"] is not None
                )
                self.assertEqual(ratio, feed.total(series))

        main_hm = cases[0]["result"]
        self.assertEqual(main_hm["cash"]["years"], [2001, 2002, 2003, 2004])
        self.assertEqual(main_hm["cash"]["months"], 48)
        self.assertEqual(main_hm["cash"]["ratio"], (1, 1))
        self.assertEqual(main_hm["full"]["bp"], "308.44597275")
        self.assertEqual(main_hm["mixed"]["bp"], "1.46692855")
        cash_years = [row for row in result["transition_years"] if row["ready"] == 0]
        self.assertEqual([row["year"] for row in cash_years], main_hm["cash"]["years"])
        for row in cash_years:
            self.assertEqual(set(row["books"]), set(feed.BOOKS))
            for values in row["books"].values():
                self.assertEqual(values, dict(active=0, fee_bp="0.00000000",
                                              exit_bp="0.00000000", zero_return=True))

    def test_exit_cost_with_no_active_months_does_not_make_year_flat(self):
        left = leg("H", 2001, 0, 0, 100, 99, 1, 50)
        right = leg("M", 2001, 0, 0, 100, 100, 0, 0)
        row = participation((feed.Period(left, right),))["cash"]
        self.assertEqual((row["years"], row["ready"], row["ratio"]), ([2001], 0, (99, 100)))
        self.assertEqual(row["left"], dict(active=0, fee_bp="100.00000000", exit_bp="5000.00000000"))
        self.assertEqual(row["right"], dict(active=0, fee_bp="0.00000000", exit_bp="0.00000000"))

    def test_mixed_uses_ready_and_equal_weighting_of_annual_rates(self):
        first = feed.Period(
            leg("H", 2000, 6, 0, 100, 200, 1, 10),
            leg("M", 2000, 6, 0, 100, 100, 0, 0),
        )
        second = feed.Period(
            leg("H", 2001, 6, 3, 200, 205, 4, 40),
            leg("M", 2001, 6, 2, 100, 100, 0, 0),
        )
        groups = participation((first, second))
        row = groups["mixed"]
        self.assertEqual((row["months"], row["ready"], row["left"]["active"]), (24, 12, 3))
        self.assertEqual((row["left"]["fee_bp"], row["left"]["exit_bp"]), ("150.00000000", "1500.00000000"))
        self.assertIsNone(groups["cash"]["ratio"])
        self.assertIsNone(groups["cash"]["left"]["fee_bp"])
        unknown = replace(second, left=replace(second.left, fees=None))
        self.assertIsNone(participation((first, unknown))["mixed"]["left"]["fee_bp"])
        with self.assertRaises(ValueError):
            participation((first, first))

    def test_partial_2019_has_no_full_year_costs(self):
        main = participation(feed.series("H-M", 270))
        early = participation(feed.series("H-M", 264))
        extended = participation(feed.series("H-M", 300))
        self.assertEqual(main["full"], early["full"])
        self.assertEqual(main["mixed"], early["mixed"])
        row = main["partial"]
        self.assertEqual((row["years"], row["months"], row["ready"]), ([2019], 6, 6))
        self.assertEqual(row["bp"], "-19.01906778")
        for book in ("left", "right"):
            self.assertEqual(row[book], dict(active=6, fee_bp=None, exit_bp=None))
        self.assertIn(2019, extended["full"]["years"])
        self.assertNotEqual(extended["full"]["left"]["fee_bp"], main["full"]["left"]["fee_bp"])


if __name__ == "__main__":
    unittest.main()
