import unittest

from order import PAIRS, RATE_GRID, first_thresholds, order_tables


class RankingTest(unittest.TestCase):
    def test_exact_tie_at_price_cap(self):
        self.assertEqual(first_thresholds(20, 5, 4), (4, None))
        self.assertEqual(first_thresholds(-20, 5, 5), (4, 5))

    def test_first_integer_can_skip_equality(self):
        self.assertEqual(first_thresholds(21, 5, 5), (5, 5))
        self.assertEqual(first_thresholds(21, 5, 4), (None, None))

    def test_no_initial_order_or_decreasing_advantage(self):
        for gap, approach in ((0, 5), (10, 0), (10, -5)):
            self.assertEqual(first_thresholds(gap, approach, 100), (None, None))

    def test_piecewise_formula_matches_direct_two_level_valuation(self):
        books = {"H": {"A": 3, "B": 2}, "B": {"A": 5, "B": 1}, "M": {"B": 4}}
        marks = {"A": 20, "B": 21}
        bases = {"H": 2_000_000, "B": 2_022_500, "M": 2_000_000}
        states = {}
        for model, book in books.items():
            nominal = sum(qty * marks[issue] for issue, qty in book.items())
            for fee in RATE_GRID:
                rights = 50_000
                states[model, fee] = {
                    "cash_micro": bases[model] - (10_000 - fee) * nominal - rights,
                    "rights_micro": rights,
                    "status": "PRO_FORMA" if model == "M" and fee == 50 else "FIXED",
                }

        def direct(left, right, fee, depth, step):
            outcomes = {}
            for model in (left, right):
                units = sum(qty * marks[issue] - step * max(0, qty - depth)
                            for issue, qty in books[model].items())
                state = states[model, fee]
                outcomes[model] = state["cash_micro"] + state["rights_micro"] + (10_000 - fee) * units
            return outcomes[left] - outcomes[right]

        output = order_tables(books, marks, states)
        for left, right in PAIRS:
            for fee in RATE_GRID:
                pair = f"{left}-{right}"
                intervals = [r for r in output["ranking_intervals.csv"]
                             if r["pair"] == pair and r["fee_bp"] == fee]
                summary, = [r for r in output["ranking_summary.csv"]
                            if r["pair"] == pair and r["fee_bp"] == fee]
                checked_depths, destroy_by_depth, reverse_by_depth = [], [], []
                for interval in intervals:
                    for depth in range(interval["d_first"], interval["d_last"] + 1):
                        checked_depths.append(depth)
                        for side, model in (("left", left), ("right", right)):
                            beyond = (interval[f"{side}_beyond_at_d_first"]
                                      - interval[f"{side}_active_issues"] * (depth - interval["d_first"]))
                            self.assertEqual(beyond, sum(max(0, q - depth) for q in books[model].values()))
                        values = [direct(left, right, fee, depth, k) for k in range(min(marks.values()) + 1)]
                        sign = (values[0] > 0) - (values[0] < 0)
                        approach = (interval["approach_at_d_first_micro_per_cent"]
                                    + interval["approach_change_per_depth_micro_per_cent"]
                                    * (depth - interval["d_first"]))
                        margin = [sign * value for value in values]
                        self.assertEqual(margin, [abs(values[0]) - approach * k for k in range(len(values))])
                        if sign:
                            destroy_by_depth.extend([(k, depth) for k, v in enumerate(margin) if v <= 0][:1])
                            reverse_by_depth.extend([(k, depth) for k, v in enumerate(margin) if v < 0][:1])

                self.assertEqual(checked_depths, list(range(6)))
                self.assertEqual((summary["first_destroy_k"], summary["first_destroy_d"]),
                                 min(destroy_by_depth, default=(None, None)))
                self.assertEqual((summary["first_reverse_k"], summary["first_reverse_d"]),
                                 min(reverse_by_depth, default=(None, None)))
                self.assertEqual(summary["depths_with_destroy"], len(destroy_by_depth))
                self.assertEqual(summary["depths_with_reverse"], len(reverse_by_depth))
                expected = "PRO_FORMA" if "M" in (left, right) and fee == 50 else "FIXED"
                self.assertEqual(summary["status"], expected)
                if bases[left] == bases[right]:
                    self.assertEqual(summary["range_result"], "INITIAL_TIE")

                for witness in output["ranking_witnesses.csv"]:
                    if witness["pair"] == pair and witness["fee_bp"] == fee:
                        self.assertEqual(witness["gap_micro"], direct(left, right, fee, witness["d"], witness["k"]))
                        self.assertEqual(witness["gap_previous_micro"],
                                         direct(left, right, fee, witness["d"], witness["k_previous"]))


if __name__ == "__main__":
    unittest.main()
