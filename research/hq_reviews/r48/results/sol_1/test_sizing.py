"""Точные границы и проверка сохраненных достигающих масок"""

import csv
from fractions import Fraction as F
import json
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r48.results.sol_1.inputs import ALLOCATE, MASKS, PAYOUTS, read_designs, verified
from research.hq_reviews.r48.results.sol_1.ladder import BUY_MICRO_PER_CENT as U, RULES, Ladder, Lookup, leftover_extrema
from research.hq_reviews.r48.results.sol_1.run import allocator
from research.hq_reviews.r48.results.sol_1.study import describe_mask, summarize_transitions


class LadderTests(unittest.TestCase):
    def test_exact_tie_at_critical_cash_and_saturation(self):
        book = Ladder([("B", 1, 1), ("A", 3, 1)])
        tie = 2 * U
        parts = book.partition(0, 5 * U, "REMAINDER")
        lookup = Lookup(parts)
        self.assertEqual(lookup.at(tie - 1), (1, 0))
        self.assertEqual(lookup.at(tie), (2, 0))
        self.assertEqual(lookup.at(tie + 1), (2, 0))
        self.assertEqual(lookup.at(book.full), (3, 1))
        self.assertEqual(lookup.at(book.full + 1), (3, 1))

    def test_rank_switch_can_reduce_quantity_and_reserved_amount(self):
        book = Ladder([("A", 5, 10), ("B", 2, 15)])
        cash = F(book.full, 3)
        lookup = Lookup(book.partition(cash - 1, cash + 1, "REMAINDER"))
        self.assertEqual(lookup.at(cash - 1), (1, 1))
        self.assertEqual(lookup.at(cash), (2, 0))
        self.assertEqual(book.reserve(lookup.at(cash - 1)) - book.reserve(lookup.at(cash)), 5 * U)
        summary, witness = summarize_transitions({}, book, lookup.parts)
        self.assertEqual((summary["issue_loss_transitions"], summary["reserve_drop_transitions"]), (1, 1))
        self.assertIsNotNone(witness["max_reserve_drop"])

    def test_affordability_can_change_the_vector_without_a_rank_switch(self):
        book = Ladder([("A", 1, 5), ("B", 2, 3), ("C", 1, 1)])
        boundary = 3 * U
        lookup = Lookup(book.partition(boundary - 5, boundary + 5, "REMAINDER"))
        self.assertEqual(lookup.at(boundary - 1), (0, 0, 1))
        self.assertEqual(lookup.at(boundary), (0, 1, 0))

    def test_leftover_continuous_supremum_and_integer_maximum(self):
        book = Ladder([("A", 2, 1)])
        sup, integer_max = leftover_extrema(book, book.partition(0, book.full, "FLOOR"))
        assert sup is not None and integer_max is not None
        self.assertEqual((sup[0], sup[1], integer_max[0]), (U, False, U - 1))
        attained, _ = leftover_extrema(book, book.partition(0, F(U, 2), "FLOOR"))
        assert attained is not None
        self.assertEqual((attained[0], attained[1]), (F(U, 2), True))

    def test_partition_covers_every_critical_point_and_neighbor(self):
        orders = [("C", 5, 4), ("A", 4, 3), ("B", 3, 6)]
        book = Ladder(orders)
        allocate = allocator(ROOT, ALLOCATE)
        for rule in RULES:
            parts = book.partition(0, book.full + 1, rule)
            lookup = Lookup(parts)
            critical = book.critical(F(), F(book.full + 1), rule)
            for left, right in zip(critical, critical[1:]):
                for cash in (left, (left + right) / 2, right):
                    expected = allocate(cash, list(reversed(orders)), rule)
                    self.assertEqual(lookup.at(cash), tuple(expected[sid] for sid in book.ids))
            for a, b in zip(parts, parts[1:]):
                self.assertEqual(a.high, b.low)
                self.assertNotEqual(a.high_included, b.low_included)
                self.assertNotEqual(a.vector, b.vector)


def read_output(path):
    with path.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def check_saved(destination):
    test = unittest.TestCase()
    designs = read_designs(verified(ROOT))
    allocate = allocator(ROOT, ALLOCATE)
    sizes = read_output(destination / "sizing.csv")
    intervals = read_output(destination / "intervals.csv")
    breaks = read_output(destination / "discontinuities.csv")
    comparisons = read_output(destination / "remainder.csv")
    evidence = json.loads((destination / "witnesses.json").read_bytes())
    receipt = json.loads((destination / "receipt.json").read_bytes())
    test.assertEqual((len(sizes), len(breaks), len(comparisons)), (12, 12, 6))
    test.assertEqual(len(intervals), receipt["interval_rows"])
    test.assertEqual({(r["model"], r["payout"], r["rule"]) for r in sizes},
                     {(m, p, k) for m in designs for p in PAYOUTS for k in RULES})
    for row in sizes:
        model, payout, rule = row["model"], row["payout"], row["rule"]
        design = designs[model]
        group = [r for r in intervals if (r["model"], r["payout"], r["rule"]) == (model, payout, rule)]
        low, high = design.domain(payout)
        test.assertEqual((F(group[0]["lower_micro"]), F(group[-1]["upper_micro"])), (low, high))
        test.assertEqual((group[0]["lower_included"], group[-1]["upper_included"]), ("YES", "YES"))
        for a, b in zip(group, group[1:]):
            test.assertEqual(a["upper_micro"], b["lower_micro"])
            test.assertNotEqual(a["upper_included"], b["lower_included"])
            test.assertNotEqual(a["quantities"], b["quantities"])
        for column, mask_column, measure in (
            ("max_removed_shares", "max_removed_mask", "removed_shares"),
            ("min_unused_micro", "min_unused_mask", "unused_micro"),
            ("max_unused_micro", "max_unused_mask", "unused_micro"),
        ):
            selected = describe_mask(design, model, payout, int(row[mask_column]), allocate)
            packets = selected["packets"]
            assert isinstance(packets, dict)
            test.assertEqual(int(row[column]), packets[rule][measure])
        test.assertLessEqual(int(row["distinct_packets"]), len(group))
        test.assertEqual(int(row["mask_count"]), MASKS)

        breaks_row = next(b for b in breaks if (b["model"], b["payout"], b["rule"]) == (model, payout, rule))
        witness = evidence[model][payout]["transitions"][rule]
        for label, amount_field in (("max_issue_loss", "max_shares_lost"),
                                    ("max_reserve_drop", "max_reserve_drop_micro")):
            value = witness[label]
            if value is None:
                test.assertEqual(int(breaks_row[amount_field]), 0)
                continue
            for side in ("before", "after"):
                cash = F(value[f"{side}_sample_micro"])
                test.assertEqual(allocate(cash, list(design.ladder.orders), rule), value[side]["quantities"])
            test.assertLess(F(value["before_sample_micro"]), F(value["after_sample_micro"]))
            magnitude = (-value["reserve_change_micro"] if label == "max_reserve_drop" else
                         sum(-change for change in value["changes"].values() if change < 0))
            test.assertEqual(int(breaks_row[amount_field]), magnitude)

    for row in comparisons:
        model, payout = row["model"], row["payout"]
        if int(row["masks_with_added_shares"]):
            example = evidence[model][payout]["masks"]["largest_return"]
            values = example["packets"]
            test.assertEqual(
                (values["REMAINDER"]["reserve_micro"] - values["FLOOR"]["reserve_micro"]) // U,
                int(row["max_returned_limit_nominal_cents"]),
            )
        example = evidence[model][payout]["masks"]["tradeoff"]
        if example is not None:
            values = example["packets"]
            test.assertGreater(values["REMAINDER"]["reserve_micro"], values["FLOOR"]["reserve_micro"])
            test.assertGreater(F(values["REMAINDER"]["mean_absolute_share_error"]),
                               F(values["FLOOR"]["mean_absolute_share_error"]))
    test.assertEqual((receipt["allocation_comparisons"], receipt["submission"], receipt["valuation_rows_read"],
                      receipt["actual_market_execution"]), (12 * MASKS, "STOP", 0, "UNKNOWN"))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(LadderTests)
    if len(sys.argv) > 1:
        destination = Path(sys.argv[1])
        suite.addTest(unittest.FunctionTestCase(lambda: check_saved(destination),
                                               description="Сверка границ и достигающих масок"))
    sys.exit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
