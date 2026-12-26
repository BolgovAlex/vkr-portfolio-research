import random
import unittest
from itertools import product

from budget import (
    MODELS,
    budget_tables,
    max_beyond_shares,
    minimum_shared_depth,
    minimum_uniform_depth,
    remaining_shares,
)


def cover(books, depth):
    return {
        model: sum(min(qty, depth[issue]) for issue, qty in book.items())
        for model, book in books.items()
    }


class FeeDepthTests(unittest.TestCase):
    def test_uniform_previous_step_and_equality(self):
        quantities = (2, 4)
        limit = max_beyond_shares(sum(quantities), 28, 14)
        depth = minimum_uniform_depth(quantities, limit)
        self.assertEqual(depth, 2)
        self.assertEqual(remaining_shares(quantities, depth) * 14, 28)
        self.assertGreater(remaining_shares(quantities, depth - 1) * 14, 28)

    def test_zero_step_and_zero_tariff(self):
        quantities = (2, 4)
        self.assertEqual(minimum_uniform_depth(quantities, max_beyond_shares(6, 0, 0)), 0)
        self.assertEqual(minimum_uniform_depth(quantities, max_beyond_shares(6, 0, 14)), 4)

    def test_one_layer_counts_for_all_three_alternatives(self):
        books = {"H": {"a": 4}, "B": {"a": 3}, "M": {"a": 2}}
        result = minimum_shared_depth(books, ("a",), dict.fromkeys(MODELS, 2))
        self.assertEqual(result.depths, {"a": 2})
        self.assertEqual(result.lower_bound, 2)

    def test_pair_lower_bound_is_attainable(self):
        books = {"H": {"a": 2, "c": 3}, "B": {"a": 2, "b": 3}, "M": {"a": 2, "c": 3}}
        required = dict.fromkeys(MODELS, 4)
        result = minimum_shared_depth(books, ("a", "b", "c"), required)
        self.assertEqual(cover(books, result.depths), required)
        self.assertEqual(sum(result.depths.values()), 6)
        self.assertEqual((result.lower_bound, result.lower_bound_models, result.overlap_in_subset), (6, ("H", "B"), 2))

    def test_exact_fallback_if_subset_lower_bound_is_strict(self):
        books = {"H": {"a": 1, "b": 1}, "B": {"a": 1, "c": 1}, "M": {"b": 1, "c": 1}}
        result = minimum_shared_depth(books, ("a", "b", "c"), dict.fromkeys(MODELS, 1))
        self.assertEqual(result.lower_bound, 1)
        self.assertEqual(sum(result.depths.values()), 2)
        self.assertTrue(all(size >= 1 for size in cover(books, result.depths).values()))

    def test_small_instances_agree_with_complete_depth_grid(self):
        rng = random.Random(56)
        issues = ("a", "b", "c")
        for _ in range(32):
            books = {model: {issue: rng.randrange(4) for issue in issues} for model in MODELS}
            required = {model: rng.randint(0, sum(books[model].values())) for model in MODELS}
            grids = [range(max(books[model][issue] for model in MODELS) + 1) for issue in issues]
            by_depth = (
                (sum(depths), cover(books, dict(zip(issues, depths, strict=True))))
                for depths in product(*grids)
            )
            exact = min(total for total, covered in by_depth if all(covered[m] >= required[m] for m in MODELS))
            actual = minimum_shared_depth(books, issues, required)
            self.assertEqual(sum(actual.depths.values()), exact)
            self.assertTrue(all(cover(books, actual.depths)[m] >= required[m] for m in MODELS))

    def test_report_flags_book_and_joint_financing_separately(self):
        books = {"H": {"a": 2}, "B": {"a": 1}, "M": {"a": 2}}
        states = {
            (model, fee): {"status": "PRO_FORMA" if model == "H" and fee == 50 else "FIXED"}
            for model, fee in product(MODELS, (0, 3, 5, 10, 25, 50))
        }
        rows = budget_tables(books, {"a": 500}, states)["depth_budget.csv"]
        self.assertEqual(len(rows), 126)
        selected = next(row for row in rows if (row["model"], row["fee_bp"], row["k"]) == ("B", 50, 0))
        self.assertEqual((selected["status"], selected["common_status"], selected["common_d"]), ("FIXED", "PRO_FORMA", 0))


if __name__ == "__main__":
    unittest.main()
