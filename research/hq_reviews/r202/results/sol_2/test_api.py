from fractions import Fraction
from pathlib import Path
import sys
import unittest


HERE = Path(__file__).resolve()
sys.path[:0] = [str(HERE.parents[3]), str(HERE.parent)]

from api import render, statement


def case(side="BUY", filled=50):
    d = 1 if side == "BUY" else -1
    price = 10000 + d * 6
    signal = 36000 * 10**9
    return {
        "symbol": "TEST", "side": side, "d": d,
        "mid2": 20000, "safe": price, "p0": price, "cap": 0,
        "signal_ns": signal, "arrival_ns": signal + 10**9, "delay_ms": 1000,
        "shares": 100, "lo": filled, "hi": filled, "visible_hi": filled,
        "q0": filled, "g0": filled * price, "blocks": [],
    }


class StatementTests(unittest.TestCase):
    def test_purchase_passes_on_execution_and_exceeds_budget_with_remainder(self):
        r = statement(case(), 50, 500300, 20030)
        self.assertEqual((r["filled"], r["unfilled"]), (50, 50))
        self.assertEqual(r["price_cents"], "300")
        self.assertEqual(r["fee_cents"], "15009/100")
        self.assertEqual(r["opportunity_cents"], "750")
        self.assertEqual(r["execution_bp"], "45009/10000")
        self.assertEqual(r["total_cents"], "120009/100")
        self.assertEqual(r["total_bp"], "120009/10000")
        self.assertEqual((r["execution_status"], r["total_status"]), ("PASS", "FAIL"))
        cash = r["cash"]
        self.assertEqual(Fraction(cash["initial_reserve_cents"]), Fraction(100090018, 100))
        self.assertEqual(Fraction(cash["purchase_debit_cents"]), Fraction(50045009, 100))
        self.assertEqual(cash["released_reserve_cents"], cash["purchase_debit_cents"])

    def test_sale_receivable_has_no_immediate_spendable_delta(self):
        r = statement(case("SELL"), 50, 499700, 20030)
        self.assertEqual(r["opportunity_cents"], "-750")
        self.assertEqual(r["total_cents"], "-30009/100")
        self.assertEqual(Fraction(r["cash"]["sale_receivable_cents"]), Fraction(49955009, 100))
        self.assertEqual(r["cash"]["spendable_delta_cents"], "0")
        shown = render(r)
        self.assertIn("10:00:01 - условно исполнено 50, отменено 50", shown)
        self.assertIn("10:30:00 - оценка остатка -7,5 USD", shown)

    def test_gross_must_be_feasible_for_the_same_quantity(self):
        c = dict(case(), p0=10004, cap=2, g0=500200, lo=51, hi=52, visible_hi=52,
                 blocks=[[4, 11, 1, 4]])
        self.assertEqual(statement(c, 51, 510205, 20030)["gross_cents"], 510205)
        self.assertEqual(statement(c, 52, 520212, 20030)["gross_cents"], 520212)
        with self.assertRaisesRegex(ValueError, "STOP"):
            statement(c, 51, 520212, 20030)

    def test_zero_fill_preserves_equality_at_ten_basis_points(self):
        c = case(filled=0)
        at_limit = statement(c, 0, 0, 20020)
        over_limit = statement(c, 0, 0, 20021)
        self.assertEqual((at_limit["total_bp"], at_limit["total_status"]), ("10", "PASS"))
        self.assertEqual((over_limit["total_bp"], over_limit["total_status"]), ("21/2", "FAIL"))
        self.assertEqual(at_limit["fee_cents"], "0")
        cash = at_limit["cash"]
        self.assertEqual(cash["released_reserve_cents"], cash["initial_reserve_cents"])
        self.assertEqual(cash["spendable_delta_cents"], "0")

    def test_no_mark_even_if_full_and_invalid_mark_rejected(self):
        c = case(filled=100)
        r = statement(c, 100, 1000600, None)
        self.assertEqual(r["panel"], "NO_MARK")
        for key in ("mark_ns", "opportunity_cents", "total_cents", "total_bp", "total_status"):
            self.assertIsNone(r[key])
        self.assertEqual(r["fee_cents"], "15009/50")
        self.assertIn("NO_MARK", render(r))
        with self.assertRaisesRegex(ValueError, "STOP"):
            statement(c, 100, 1000600, 0)

    def test_hidden_tail_is_identified_for_the_owner(self):
        c = dict(case(filled=0), p0=10004, cap=2, q10=0, g10=0, tail_possible=True, edge=0, hi=2)
        r = statement(c, 2, 20011, 20030)
        self.assertTrue(r["uses_tail"])
        self.assertIn("неизвестного хвоста", render(r))


if __name__ == "__main__":
    unittest.main()
