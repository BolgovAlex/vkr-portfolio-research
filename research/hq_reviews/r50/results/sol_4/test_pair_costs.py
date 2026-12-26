"""Авторские проверки общего количества и остаточных затрат"""

import sys
import unittest
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from research.hq_reviews.r50.results.sol_4.pair_costs import analyze_pairs


def trade(model, signed_qty, execution="2020-01-02", step=1, mark_cents=1000, price_cents=1010,
          fee=None, security_id="A"):
    if fee is None:
        fee = 3 * price_cents * abs(signed_qty)
    move = 10_000 * signed_qty * (price_cents - mark_cents)
    return {
        "model": model,
        "signal": "2019-12-31" if step <= 21 else "2020-01-31",
        "execution": execution,
        "step": step,
        "security_id": security_id,
        "signed_qty": signed_qty,
        "mark_cents": mark_cents,
        "price_cents": price_cents,
        "commission_micro": fee,
        "price_move_micro": move,
        "total_shortfall_micro": move + fee,
    }


def comparison(*trades):
    return [row for row in analyze_pairs(trades)["pair_costs.csv"][1] if row["pair"] == "B-H"]


class PairCostsTests(unittest.TestCase):
    def test_equal_prices_with_unequal_quantities(self):
        row, = comparison(trade("B", 3), trade("H", 2))
        self.assertEqual((row["common_qty"], row["common_side"]), (2, "BUY"))
        self.assertEqual(row["common_shortfall_delta_micro"], 0)
        self.assertEqual(row["left_remainder_qty"], 1)
        self.assertEqual(row["left_remainder_price_micro"], 100_000)
        self.assertEqual(row["left_remainder_commission_micro"], 3_030)
        self.assertEqual(row["shortfall_delta_micro"], 103_030)

    def test_different_prices_on_shared_volume(self):
        row, = comparison(trade("B", 2, price_cents=1020), trade("H", 1))
        self.assertEqual(row["common_price_delta_micro"], 100_000)
        self.assertEqual(row["common_commission_delta_micro"], 30)
        self.assertEqual(row["remainder_shortfall_delta_micro"], 203_060)
        self.assertEqual(row["shortfall_delta_micro"], 303_090)

    def test_sales_sign_and_opposite_directions(self):
        row, = comparison(trade("B", 1), trade("H", -2))
        self.assertEqual(row["common_qty"], 0)
        self.assertEqual((row["left_remainder_qty"], row["right_remainder_qty"]), (1, 2))
        self.assertEqual(row["right_remainder_price_micro"], -200_000)
        self.assertEqual(row["shortfall_delta_micro"], 296_970)

        row, = comparison(trade("B", -1, price_cents=1020), trade("H", -1))
        self.assertEqual((row["common_side"], row["common_qty"]), ("SELL", 1))
        self.assertEqual(row["common_price_delta_micro"], -100_000)
        self.assertEqual(row["shortfall_delta_micro"], -99_970)

    def test_unmatched_and_period_boundaries(self):
        trades = [
            trade("H", 3, execution="2020-01-31", step=21),
            trade("B", 1, execution="2020-02-03", step=22),
        ]
        rows = comparison(*trades)
        self.assertEqual([row["period"] for row in rows], ["JAN", "FEB"])
        self.assertEqual([row["abs_rank_whole"] for row in rows], [1, 2])
        self.assertEqual([row["abs_rank_period"] for row in rows], [1, 1])
        self.assertEqual([row["common_qty"] for row in rows], [0, 0])
        self.assertEqual(rows[0]["left_price_cents"], "")
        totals = {row["period"]: row["shortfall_delta_micro"]
                  for row in analyze_pairs(trades)["pair_cost_summary.csv"][1] if row["pair"] == "B-H"}
        self.assertEqual(totals, {"WHOLE": -206_060, "JAN": -309_090, "FEB": 103_030})

    def test_fractional_fee_is_not_rounded(self):
        row, = comparison(trade("B", 2, fee=1), trade("H", 1, fee=0))
        self.assertEqual(row["common_commission_delta_micro"], "1/2")
        self.assertEqual(row["left_remainder_commission_micro"], "1/2")
        self.assertEqual(row["remainder_shortfall_delta_micro"], "200001/2")
        self.assertEqual(row["shortfall_delta_micro"], 100_001)

    def test_duplicate_and_mismatched_metadata_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "ключ"):
            comparison(trade("B", 1), trade("B", 2))
        with self.assertRaisesRegex(ValueError, "шаг"):
            comparison(trade("B", 1), trade("H", 2, step=2))


if __name__ == "__main__":
    unittest.main()
