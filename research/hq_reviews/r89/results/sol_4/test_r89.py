import unittest
from collections import Counter, defaultdict
from fractions import Fraction as F
from pathlib import Path
from unittest.mock import patch

from data import KNOWN, NO_HORIZON, OUTCOMES, UNKNOWN, load, read_csv
from metrics import Step, evaluate, exact_steps, step_summary
from run import calculate, scores_rows
from sensitivity import COMMON, FEE, ONE_SIDE, Asset, Pair, Root, Terms, brier, side


class FormulaTests(unittest.TestCase):
    def test_fee_and_units(self):
        asset = Asset(F(4000), F(4400), F(1, 2))
        self.assertEqual(asset.terms(F(0)).initial, F(89, 80))
        shift = F(7, 1000)
        expected = (4400 * (1 - shift) * (1 - FEE) + 50) / (4000 * (1 + shift) * (1 + FEE))
        self.assertEqual(asset.terms(FEE).gross(shift), expected)

    def test_positive_price_domain(self):
        with self.assertRaises(ValueError):
            Asset(F(0), F(10), F(0))
        pair = Pair(Terms(F(1), F(0)), Terms(F(1), F(0)))
        for mode in (COMMON, ONE_SIDE):
            with self.assertRaises(ValueError):
                pair.gap(mode, F(1))

    def test_common_crossing(self):
        pair = Pair(Terms(F(6, 5), F(0)), Terms(F(1), F(1, 10)))
        self.assertEqual(pair.threshold(COMMON), Root(F(1, 2), "CROSS"))
        self.assertGreater(pair.gap(COMMON, F(49, 100)), 0)
        self.assertEqual(pair.gap(COMMON, F(1, 2)), 0)
        self.assertLess(pair.gap(COMMON, F(51, 100)), 0)

    def test_common_equal_rights_exclude_s_one(self):
        pair = Pair(Terms(F(11, 10), F(1, 100)), Terms(F(1), F(1, 100)))
        self.assertEqual(pair.threshold(COMMON), Root(None, "EXCLUDED_ONE"))
        self.assertGreater(pair.gap(COMMON, F(9999, 10_000)), 0)

    def test_all_ties_and_tie_only_at_zero(self):
        equal = Pair(Terms(F(1), F(0)), Terms(F(1), F(0)))
        self.assertEqual(equal.threshold(COMMON), Root(F(0), "ALL_EQUAL"))
        different = Pair(Terms(F(11, 10), F(0)), Terms(F(1), F(1, 10)))
        self.assertEqual(different.threshold(COMMON), Root(F(0), "EQUALITY_AT_ZERO"))
        self.assertLess(different.gap(COMMON, F(1, 10_000)), 0)
        self.assertEqual(different.threshold(ONE_SIDE), Root(None, "NO_STRICT_WINNER"))
        self.assertEqual(different.gap(ONE_SIDE, F(1, 10)), 0)

    def test_one_side_when_second_wins_and_on_swap(self):
        pair = Pair(Terms(F(1), F(0)), Terms(F(6, 5), F(1, 10)))
        reverse = Pair(pair.j, pair.i)
        root = pair.threshold(ONE_SIDE)
        self.assertEqual(root, Root(F(3, 22), "CROSS"))
        self.assertEqual(reverse.threshold(ONE_SIDE), root)
        before, at, after = pair.witness(ONE_SIDE, root)
        self.assertIsNotNone(before)
        assert before is not None
        self.assertEqual([side(pair.gap(ONE_SIDE, s)) for s in (before, at, after)], ["J", "TIE", "I"])
        self.assertEqual(pair.gap(ONE_SIDE, after), -reverse.gap(ONE_SIDE, after))

    def test_one_side_can_have_no_admissible_root(self):
        other = Terms(F(1), F(0))
        edge = Pair(Terms(F(1), F(2)), other)
        above = Pair(Terms(F(1), F(21, 10)), other)
        self.assertEqual(edge.threshold(ONE_SIDE), Root(None, "EXCLUDED_ONE"))
        self.assertEqual(above.threshold(ONE_SIDE), Root(None, "ABOVE_DOMAIN"))

    def test_brier_on_tie_and_relabeling(self):
        p = F(3, 4)
        self.assertEqual(brier(p, "TIE"), F(5, 16))
        self.assertEqual(brier(p, "TIE"), brier(1 - p, "TIE"))
        self.assertEqual(brier(p, "I"), brier(1 - p, "J"))

    def test_right_of_cap_is_outside_grid_range(self):
        step = Step(F(1, 100), F(1), F(1, 2), F(-1), 2)
        within = step_summary(F(1), [step], F(1, 100))
        extended = step_summary(F(1), [step], None)
        self.assertEqual(within["status"], "NO_STRICT_SWITCH")
        self.assertEqual(extended["first_position"], "RIGHT")
        self.assertGreater(F(extended["witness_shift_exact"]), F(1, 100))


class ProjectionTests(unittest.TestCase):
    ROOT = Path(__file__).resolve().parents[5]

    @classmethod
    def setUpClass(cls):
        cls.observations = load(cls.ROOT)
        cls.thresholds, cls.grid, cls.roots, cls.unavailable, cls.days = calculate(cls.observations)
        cls.scores = list(scores_rows(cls.days))

    def test_full_coverage_and_no_cost_matches(self):
        self.assertEqual(Counter(row.status for row in self.observations),
                         {KNOWN: 3752, UNKNOWN: 208, NO_HORIZON: 360})
        self.assertEqual(len(self.thresholds), 4320)
        self.assertEqual(len(self.grid), 4320 * 9)
        self.assertEqual(len(self.unavailable), 568)
        self.assertTrue(all(row["winner"] == row["after_fee"] for row in self.thresholds if row["status"] == KNOWN))
        incomplete = next(row for row in self.thresholds if row["status"] == NO_HORIZON)
        self.assertTrue(incomplete["h_probability_exact"])
        self.assertEqual((incomplete["one_side_bp"], incomplete["one_side_reason"]), ("", NO_HORIZON))
        self.assertTrue(any(row["first_problem_i"] or row["first_problem_j"]
                            for row in self.unavailable if row["status"] == UNKNOWN))

    def test_orders_on_grid_and_unchanged_common_probabilities(self):
        main = [row for row in self.scores if row["scope"] == "ALL" and row["weight"] == "DATE_EQUAL"]
        one = [row for row in main if row["mode"] == ONE_SIDE]
        common = [row for row in main if row["mode"] == COMMON]
        self.assertEqual([row["order_flip_vs_fee"] for row in one], [0, 11, 133, 1253])
        self.assertEqual([row["pair_model_flip_vs_fee"] for row in one], [0, 11, 125, 1177])
        self.assertTrue(all(row["known"] == 3752 and row["model_winner"] == "H" for row in main))
        self.assertEqual({row["delta_exact"] for row in common}, {common[0]["delta_exact"]})
        self.assertTrue(all(row["order_flip_vs_fee"] == 0 for row in common))

    def test_aggregation_modes(self):
        which = {row["weight"]: row for row in self.scores
                 if row["scope"] == "ALL" and row["mode"] == COMMON and row["shift_bp"] == 0}
        self.assertEqual(which["DATE_EQUAL"]["dates_scored"], 33)
        self.assertEqual(which["COMPLETE_DATES"]["dates_scored"], 21)
        self.assertEqual(which["COMPLETE_DATES"]["known"], 2520)
        self.assertNotEqual(which["DATE_EQUAL"]["delta_exact"], which["PAIR_EQUAL"]["delta_exact"])

    def test_every_root_is_exact_and_smallest_stress_flips(self):
        self.assertEqual(Counter(row["mode"] for row in self.roots), {COMMON: 902, ONE_SIDE: 3752})
        self.assertTrue(all(F(row["at_gap_exact"]) == 0 for row in self.roots))
        target = min((row for row in self.roots if row["mode"] == ONE_SIDE),
                     key=lambda row: F(row["shift_exact"]))
        self.assertEqual(F(target["shift_exact"]), F(3941, 151202053))
        self.assertEqual((target["left_winner"], target["right_winner"]), ("I", "J"))
        self.assertLess(F(target["left_delta_exact"]), 0)
        self.assertGreater(F(target["right_delta_exact"]), 0)

    def test_exact_year_switch_witness_recomputed(self):
        for year in ("2020", "2021"):
            with self.subTest(year=year):
                records = [obs for obs in self.observations if obs.key.year == year]
                start, steps = exact_steps(records, ONE_SIDE)
                row = step_summary(start, steps, F(1, 100))
                self.assertEqual((row["baseline_model"], row["first_position"]), ("H", "RIGHT"))
                self.assertGreater(F(row["at_delta_exact"]), 0)
                self.assertLess(F(row["right_delta_exact"]), 0)
                witness = F(row["witness_shift_exact"])
                by_day = defaultdict(list)
                for obs in records:
                    if obs.comparison is not None:
                        by_day[obs.key.day].append(evaluate(obs, obs.comparison.gap(ONE_SIDE, witness)).delta)
                direct = sum((sum(values) / len(values) for values in by_day.values()), F(0)) / len(by_day)
                self.assertEqual(direct, F(row["right_delta_exact"]))

    def test_mismatch_blocks_instead_of_repairing(self):
        bad = read_csv(self.ROOT, OUTCOMES)
        bad[0]["y_i"] = "0"
        with patch("data.read_csv", side_effect=lambda root, path: bad if path == OUTCOMES else read_csv(root, path)):
            with self.assertRaisesRegex(ValueError, "Разные исходы R89 и R80"):
                load(self.ROOT)


if __name__ == "__main__":
    unittest.main()
