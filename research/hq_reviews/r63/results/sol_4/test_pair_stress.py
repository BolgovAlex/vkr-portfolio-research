from fractions import Fraction
import json
import unittest

from pair_stress import BASIS_POINTS, CENTS, pair_stress


DAY = "2020-01-02"


def order(model, fill, close, limit, issue="SYNTHETIC.X", requested=None):
    return {
        "model": model, "signal": "2019-12-31", "date": DAY, "security_id": issue,
        "order": fill if requested is None else requested, "fill": fill,
        "close_cents": close, "limit_cents": limit, "fee_micro": abs(fill) * close * 3,
    }


def interval(result, mode, unit=CENTS):
    return next(
        row for row in result["summary"]["intervals"]
        if row["pair"] == "B-H" and row["mode"] == mode and row["unit"] == unit
    )


class PairStressTest(unittest.TestCase):
    def test_uniform_exact_tie_and_reversal_keep_the_inclusive_limit(self):
        result = pair_stress([order("B", 1, 100, 105)], {"B": 20_006, "H": 0, "M": 0}, DAY)
        row = interval(result, "UNIFORM_PAIR")
        self.assertEqual(row["uniform_cap"], 5)
        self.assertEqual(row["uniform_zero_shift"], 2)
        self.assertEqual(row["uniform_gap_at_cap_micro"], -30_009)
        self.assertEqual((row["min_gap_micro"], row["max_gap_micro"]), (-30_009, 20_006))
        self.assertTrue(row["can_reverse"])
        self.assertTrue(row["can_tie"])
        self.assertTrue(row["uniform_zero_on_whole_cents"])

        tie_only = pair_stress([order("B", 1, 100, 102)], {"B": 20_006, "H": 0, "M": 0}, DAY)
        boundary = interval(tie_only, "UNIFORM_PAIR")
        self.assertEqual(boundary["uniform_gap_at_cap_micro"], 0)
        self.assertTrue(boundary["can_tie"])
        self.assertFalse(boundary["can_reverse"])

    def test_common_key_cancels_identical_fills_independence_does_not(self):
        orders = [order("B", 2, 100, 105), order("H", 2, 100, 105)]
        result = pair_stress(orders, {"B": 1, "H": 0, "M": 0}, DAY)
        for mode in ("UNIFORM_PAIR", "SHARED_KEYS_PAIR_CAP", "SHARED_KEYS_ALL_BOOKS_LOCAL"):
            row = interval(result, mode)
            self.assertEqual((row["min_gap_micro"], row["max_gap_micro"]), (1, 1))
            self.assertFalse(row["can_reverse"])
        independent = interval(result, "INDEPENDENT_ORDER_LOCAL")
        self.assertEqual((independent["min_gap_micro"], independent["max_gap_micro"]), (-100_029, 100_031))
        self.assertTrue(independent["can_reverse"])

    def test_local_common_shock_has_witnesses_and_includes_third_books_limit(self):
        orders = [
            order("B", 2, 100, 110),
            order("H", 1, 100, 108),
            order("M", 1, 100, 101),
            order("H", -3, 100, 98, issue="SYNTHETIC.Y"),
        ]
        nav = {"B": 10_000, "H": 0, "M": 0}
        result = pair_stress(orders, nav, DAY)
        row = interval(result, "SHARED_KEYS_ALL_BOOKS_LOCAL")
        keys = [
            x for x in result["rows"]["pair_stress_keys.csv"] if x["pair"] == "B-H" and x["unit"] == CENTS
        ]
        self.assertEqual([(x["side"], x["shared_all_books_local_cap"]) for x in keys], [("buy", 1), ("sell", 2)])
        self.assertEqual([(x["shared_local_min_witness_shift"], x["shared_local_max_witness_shift"]) for x in keys],
                         [(1, 0), (0, 2)])
        for field in ("min", "max"):
            cost = sum(x["net_loss_rate_micro"] * x[f"shared_local_{field}_witness_shift"] for x in keys)
            self.assertEqual(nav["B"] - nav["H"] - cost, row[f"{field}_gap_micro"])
        self.assertEqual((row["min_gap_micro"], row["max_gap_micro"]), (-3, 69_982))

    def test_basis_point_sell_commission_is_exact_and_original_rejection_stays_out(self):
        orders = [
            order("B", -2, 4321, 4319),
            order("H", 0, 100, 98, issue="SYNTHETIC.ZERO", requested=1),
        ]
        result = pair_stress(orders, {"B": 39_988, "H": 0, "M": 0}, DAY)
        row = interval(result, "UNIFORM_PAIR", BASIS_POINTS)
        self.assertEqual(row["uniform_cap"], "20000/4321")
        self.assertEqual(Fraction(row["net_loss_rate_micro"]), Fraction(2 * 9997 * 4321, 10_000))
        self.assertEqual(row["uniform_gap_at_cap_micro"], 0)
        self.assertEqual(row["uniform_zero_shift"], "20000/4321")
        self.assertTrue(row["can_tie"])
        self.assertFalse(row["can_reverse"])
        self.assertFalse(any(x["security_id"] == "SYNTHETIC.ZERO" for x in result["rows"]["pair_stress_keys.csv"]))
        json.dumps(result, allow_nan=False)

    def test_empty_accepted_set_is_flat_and_has_no_binding_limit(self):
        result = pair_stress([], {"B": 5, "H": 5, "M": 7}, DAY)
        row = interval(result, "UNIFORM_PAIR")
        self.assertIsNone(row["uniform_cap"])
        self.assertIsNone(row["uniform_gap_at_cap_micro"])
        self.assertEqual(row["uniform_zero_case"], "ALL")
        self.assertEqual((row["min_gap_micro"], row["max_gap_micro"]), (0, 0))
        self.assertTrue(row["can_tie"])
        self.assertEqual(len(result["rows"]["pair_stress_keys.csv"]), 0)


if __name__ == "__main__":
    unittest.main()
