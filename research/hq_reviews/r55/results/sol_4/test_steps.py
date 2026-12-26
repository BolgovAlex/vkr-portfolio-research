from fractions import Fraction
from unittest import TestCase

from steps import analyze_steps


def trade(model, qty, price, cap):
    return {
        "model": model,
        "signed_qty": qty,
        "price_cents": price,
        "limit_cents": price + cap if qty > 0 else price - cap,
    }


class StepsTest(TestCase):
    def test_exact_fee_change_for_purchases_and_sales(self):
        trades = [trade("H", 1, 2000, 3), trade("B", -1, 2000, 3), trade("M", 1, 10, 0)]
        tables, curves, targets, minimax_k, crossings = analyze_steps(trades)

        self.assertEqual(curves["H"], (0, 10003, 20006, 30009))
        self.assertEqual(curves["B"], (0, 9997, 19994, 29991))
        self.assertEqual(curves["M"], (0, 0, 0, 0))
        self.assertEqual(targets, {"H": 14000, "B": 14000, "M": 70})
        self.assertEqual(crossings, {"H": 2, "B": 2, "M": None})
        self.assertEqual(minimax_k, 1)
        h, b, m = tables["quote_steps.csv"]
        self.assertEqual(h["continuous_threshold_cents"], Fraction(14_000, 10_003))
        self.assertEqual(b["continuous_threshold_cents"], Fraction(14_000, 9_997))
        self.assertEqual((m["last_below_cents"], m["threshold_status"]), (3, "UNREACHABLE"))
        chosen = next(row for row in tables["quote_minimax.csv"] if row["is_minimizer"])
        self.assertEqual(chosen["max_abs_error_micro"], 4003)
        self.assertEqual(chosen["common_exact_match"], 0)

    def test_common_exact_match_before_saturation(self):
        tables, _, _, minimax_k, crossings = analyze_steps([trade("H", 1, 10_003, 10)])
        chosen = next(row for row in tables["quote_minimax.csv"] if row["is_minimizer"])
        self.assertEqual(minimax_k, 7)
        self.assertEqual(crossings, {"H": 7, "B": 0, "M": 0})
        self.assertEqual(chosen["common_exact_match"], 1)
        self.assertEqual(chosen["minimizer_tail"], 0)

    def test_tied_adjacent_steps(self):
        # Уступки 3 и 4 дают равные по модулю отклонения
        trades = [trade("H", 1, 5001, 7), trade("H", 1, 5002, 7)]
        tables, _, _, minimax_k, _ = analyze_steps(trades)
        chosen = next(row for row in tables["quote_minimax.csv"] if row["is_minimizer"])
        self.assertEqual(minimax_k, 3)
        self.assertEqual(chosen["minimizer_high_checked_cents"], 4)
        self.assertEqual(chosen["minimizer_tail"], 0)
        self.assertEqual(chosen["max_abs_error_micro"], 10_003)

    def test_minimum_includes_constant_tail(self):
        tables, _, _, minimax_k, _ = analyze_steps([trade("H", 1, 10_003 // 2, 1)])
        chosen = next(row for row in tables["quote_minimax.csv"] if row["is_minimizer"])
        self.assertEqual(minimax_k, 1)
        self.assertEqual(chosen["minimizer_tail"], 1)
        self.assertEqual(chosen["candidates_checked"], 2)

    def test_zero_step_and_unreachable_target(self):
        tables, _, targets, minimax_k, crossings = analyze_steps([trade("H", 1, 1, 0)])
        self.assertEqual((minimax_k, targets["H"]), (0, 7))
        self.assertEqual(crossings, {"H": None, "B": 0, "M": 0})
        h, b, _ = tables["quote_steps.csv"]
        self.assertEqual(h["last_below_cents"], 0)
        self.assertIsNone(b["last_below_cents"])
        self.assertEqual(tables["quote_minimax.csv"][0]["minimizer_tail"], 1)

    def test_rejects_price_past_limit(self):
        with self.assertRaises(ValueError):
            analyze_steps([trade("H", -1, 1000, -1)])
