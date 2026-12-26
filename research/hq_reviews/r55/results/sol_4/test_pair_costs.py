import unittest
from fractions import Fraction

from pair_costs import analyze_pairs, interval_root


class FundingStatuses:
    def __getitem__(self, key):
        model, fee_bp = key
        return "PRO_FORMA" if model == "H" and fee_bp >= 9 else "FIXED"


def trade(model, quantity, mark_cents, price_cents, issue="ISSUE"):
    return {
        "model": model,
        "execution": "2020-02-03",
        "security_id": issue,
        "signed_qty": quantity,
        "mark_cents": mark_cents,
        "price_cents": price_cents,
    }


def select(tables, file, **filters):
    return [row for row in tables[file] if all(row[name] == value for name, value in filters.items())]


class PairCostsTest(unittest.TestCase):
    def test_matched_shares_use_their_own_prices(self):
        trades = [trade("B", 7, 1000, 1010), trade("H", 4, 1000, 1005)]
        tables = analyze_pairs(trades, FundingStatuses())
        key, = select(tables, "pair_cost_keys.csv", pair="B-H")
        self.assertEqual(key["common_shares"], 4)
        self.assertEqual(key["left_residual_shares"], 3)
        self.assertEqual(key["right_residual_shares"], 0)
        row, = select(tables, "pair_costs.csv", pair="B-H", dimension="PREFIX", fee_bp=10)
        self.assertEqual(row["status"], "PRO_FORMA")
        self.assertEqual(row["movement_diff_micro"], 500_000)
        self.assertEqual(row["fee_diff_micro"], 30_500)
        self.assertEqual(row["common_total_diff_micro"], 200_200)
        self.assertEqual(row["residual_total_diff_micro"], 330_300)
        self.assertEqual(row["total_diff_micro"], 530_500)

    def test_opposite_sides_stay_separate(self):
        trades = [trade("B", 2, 1000, 1010), trade("H", -3, 1000, 992)]
        tables = analyze_pairs(trades, FundingStatuses())
        buy, sale = select(tables, "pair_cost_keys.csv", pair="B-H")
        self.assertEqual((buy["side"], sale["side"]), ("BUY", "SELL"))
        self.assertEqual((buy["common_shares"], sale["common_shares"]), (0, 0))
        self.assertEqual((buy["left_residual_shares"], sale["right_residual_shares"]), (2, 3))
        self.assertEqual(sale["right_residual_movement_micro"], 240_000)
        issue, = select(tables, "pair_cost_roots.csv", pair="B-H", dimension="ISSUE")
        self.assertEqual(issue["movement_diff_micro"], -40_000)
        self.assertEqual(issue["fee_diff_micro_per_bp"], -956)

    def test_exact_fractional_crossing_with_pair_status(self):
        trades = [trade("B", 2, 2003, 2001), trade("H", 1, 2003, 2001)]
        tables = analyze_pairs(trades, FundingStatuses())
        root, = select(tables, "pair_cost_roots.csv", pair="B-H", dimension="PREFIX")
        self.assertEqual(root["root_kind"], "CROSSING")
        self.assertEqual(root["root_fee_bp"], Fraction(20_000, 2001))
        self.assertEqual(root["status_at_root"], "PRO_FORMA")
        self.assertEqual((root["sign_0"], root["sign_50"]), (-1, 1))

    def test_endpoints_identity_and_outside(self):
        self.assertEqual(interval_root(0, -1), ("ENDPOINT", 0))
        self.assertEqual(interval_root(-100, 2), ("ENDPOINT", 50))
        self.assertEqual(interval_root(0, 0), ("IDENTICAL", None))
        self.assertEqual(interval_root(-200, 1), ("NO_ROOT_IN_RANGE", None))
        self.assertEqual(interval_root(10, 0), ("NO_ROOT_IN_RANGE", None))

    def test_reject_duplicate_trades(self):
        trades = [trade("B", 2, 2003, 2001), trade("B", -1, 2003, 2001)]
        with self.assertRaisesRegex(ValueError, "Повтор сделки"):
            analyze_pairs(trades, FundingStatuses())


if __name__ == "__main__":
    unittest.main()
