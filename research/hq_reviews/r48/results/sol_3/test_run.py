import unittest
from itertools import product

from regions import affected_regions, allocation_segments
from run import (
    CLOSE, DELAY_ALL, HERE, MODELS, PAIRS, PLAN, R48, RULES, calculate_sizing, compare_pair,
    load_valuation, nav_grid, nav_sensitivity, verified,
)

ROOT = HERE.parents[4]


class BudgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        namespace = {}
        exec(compile(verified(ROOT, f"{R48}/allocate.py"), "r48/allocate.py", "exec"), namespace)
        cls.allocate = staticmethod(namespace["allocate"])

    def test_exact_tie_before_reordering(self):
        book = (("A", 2, 1), ("B", 5, 2))
        regions = allocation_segments(40_011, 40_013, book, "REMAINDER")
        self.assertEqual(regions, [(40_011, 40_012, (1, 1)), (40_013, 40_013, (0, 2))])
        self.assertEqual(affected_regions(40_011, 40_013, book, "REMAINDER", 1),
                         [(40_012, 40_012, (-1, 1))])

    def test_intervals_cover_synthetic_cash_at_every_micro(self):
        book = (("A", 3, 1), ("B", 1, 1), ("C", 2, 1))
        lo, hi = 0, 60_020
        for rule in RULES:
            expected_start = lo
            for left, right, packet in allocation_segments(lo, hi, book, rule):
                self.assertEqual(left, expected_start)
                for cash in range(left, right + 1):
                    self.assertEqual(tuple(self.allocate(cash, book, rule).values()), packet, (rule, cash))
                expected_start = right + 1
            self.assertEqual(expected_start, hi + 1)


class PinnedInputsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sizing = calculate_sizing(ROOT)
        cls.valuation = load_valuation(ROOT, cls.sizing.orders, cls.sizing.balances)

    def test_timing_only_moves_right_at_same_quantities(self):
        for model, right in zip(MODELS, (78_720_000, 0, 79_950_000)):
            for rule in RULES:
                plan, delay, omission = [
                    self.valuation.state_at(self.sizing, model, rule, 0, profile)
                    for profile in (PLAN, "KKDKK", "KKOKK")
                ]
                self.assertEqual(self.sizing.events[2].payment, CLOSE)
                self.assertEqual(delay["reserve_cash_micro"], plan["reserve_cash_micro"])
                self.assertEqual(delay["settled_ledger_micro"], plan["settled_ledger_micro"] - right)
                self.assertEqual(delay["open_rights_at_close_micro"], plan["open_rights_at_close_micro"] + right)
                self.assertEqual(delay["nav_micro"], plan["nav_micro"])
                self.assertEqual(omission["nav_micro"], plan["nav_micro"] - right)

    def test_largest_floor_package_and_remainder_swap(self):
        for model, rule, mask, count, reserve, nav in (
            ("M", "FLOOR", 4096, 7, 822_166_576, -234_603),
            ("H", "REMAINDER", 800, -1, -23_367_008, 4_905),
        ):
            plan = self.valuation.state_at(self.sizing, model, rule, mask, PLAN)
            delay = self.valuation.state_at(self.sizing, model, rule, mask, DELAY_ALL)
            delta = lambda field: plan[field] - delay[field]
            self.assertEqual(sum(self.sizing.packet(model, rule, mask, PLAN)) -
                             sum(self.sizing.packet(model, rule, mask, DELAY_ALL)), count)
            self.assertEqual(delta("reserve_cash_micro"), 20_480_000)
            self.assertEqual(delta("reserved_micro"), reserve)
            self.assertEqual(delta("nav_micro"), nav)
            self.assertEqual(delta("nav_micro"), sum(delta(field) for field in (
                "settled_ledger_micro", "unsettled_ledger_micro", "open_rights_at_close_micro", "equity_micro",
            )))

    def test_grouped_comparison_matches_direct_profiles_for_all_masks(self):
        sizing, valuation = self.sizing, self.valuation
        summaries, bounds, examples, _ = nav_sensitivity(sizing, valuation)
        grid = nav_grid(valuation.archive, valuation.prices, sizing.orders, sizing.cash, sizing.sizes)
        raw_codes = tuple("".join(codes) for codes in product("KDO", "KDO", "KDO", "KO", "KO"))
        self.assertEqual(sizing.profiles, raw_codes)
        for (left, right), rule in product(PAIRS, RULES):
            left_index, right_index = MODELS.index(left), MODELS.index(right)
            differences = [
                [a - b for a, b in zip(grid[left, rule, flag], grid[right, rule, flag])]
                for flag in (0, 1)
            ]
            baseline_signs = [(value > 0) - (value < 0) for value in differences[1]]
            reversals, touches, departures, delay_reversals = set(), set(), set(), set()
            best = (6, 0, "")
            nearest = max(map(abs, differences[1]))
            seen_bounds = {}
            for codes in raw_codes:
                event_count = 5 - codes.count("K")
                offset = 0
                for event, code in zip(sizing.events, codes):
                    if code == "O":
                        offset += event.amounts[right_index] - event.amounts[left_index]
                alternative = differences[int(codes[1] == "K")]
                delay_only = "O" not in codes
                for mask, (original_sign, base) in enumerate(zip(baseline_signs, alternative)):
                    new_value = base + offset
                    new_sign = (new_value > 0) - (new_value < 0)
                    nearest = min(nearest, abs(new_value))
                    lo, hi = seen_bounds.get(original_sign, (new_value, new_value))
                    seen_bounds[original_sign] = min(lo, new_value), max(hi, new_value)
                    if original_sign * new_sign < 0:
                        reversals.add(mask)
                        if delay_only:
                            delay_reversals.add(mask)
                        best = min(best, (event_count, mask, codes))
                    elif original_sign and not new_sign:
                        touches.add(mask)
                    elif not original_sign and new_sign:
                        departures.add(mask)
            pair = f"{left}-{right}"
            row = next(item for item in summaries if (item["pair"], item["rule"]) == (pair, rule))
            self.assertEqual(row["strict_reversal_masks"], len(reversals))
            self.assertEqual(row["touch_zero_masks"], len(touches))
            self.assertEqual(row["zero_to_nonzero_masks"], len(departures))
            self.assertEqual(row["delay_only_strict_reversal_masks"], len(delay_reversals))
            self.assertEqual(row["min_abs_delta_nav_micro"], nearest)
            self.assertEqual((row["strict_reversal_min_events"], row["strict_reversal_mask"],
                              row["strict_reversal_profile"]), best)
            for bound in (item for item in bounds if (item["pair"], item["rule"]) == (pair, rule)):
                self.assertEqual((bound["min_delta_nav_micro"], bound["max_delta_nav_micro"]),
                                 seen_bounds[bound["plan_sign"]])
            example = next(item for item in examples if (item["pair"], item["rule"]) == (pair, rule))
            self.assertLess(example["plan_delta_nav_micro"] * example["alternative_delta_nav_micro"], 0)

    def test_comparison_distinguishes_strict_reversal_and_zero(self):
        groups = {
            0: {-4: (1, "KDKKO"), 0: (1, "KDKKK"), 4: (2, "KDOKK")},
            1: {-11: (1, "KKOKK"), 0: (0, PLAN), 11: (1, "KKKKO")},
        }
        counts, _, examples, nearest = compare_pair([10, 0, -10, 11], [4, 0, -4, 600], groups)
        self.assertEqual(counts["strict_reversal_masks"], 2)
        self.assertEqual(counts["touch_zero_masks"], 3)
        self.assertEqual(counts["baseline_zero_masks"], 1)
        self.assertEqual(counts["zero_to_nonzero_masks"], 1)
        self.assertEqual(counts["any_sign_change_masks"], 4)
        self.assertEqual(nearest[0], 0)
        self.assertEqual(examples["STRICT_REVERSAL"], (1, 0, "KKOKK"))


if __name__ == "__main__":
    unittest.main()
