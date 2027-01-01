"""Авторские проверки послерасчетного разложения R185"""

from copy import deepcopy
from fractions import Fraction
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r185 import feed
from r185.results.sol_4.api import cost, study


def _cash_limited_case():
    state = feed.plan("H")
    book = state["book"]
    book.update(cash=3_000_900, old={}, claims={"71/D/TEST_C": 100 * feed.USD})
    order = {"TEST_C": [1, 300]}
    state["choices"]["H"].update(
        target={"TEST_C": 2}, ticket=dict(sells={}, buys=order, reserve=3_000_900),
    )
    state["sales"] = dict(sales={}, guard=dict(buys=order, reserve=3_000_900, status="FULL"))
    state["buys"] = dict(buys={"TEST_C": dict(qty=1, price=300, fee=900, net=-3_000_900)})
    bar = deepcopy(book["history"][-1])
    bar["step"] += 1
    bar["marks"]["TEST_C"] = 305
    new_book = dict(book, step=bar["step"], cash=0, old={"TEST_C": 1}, history=[*book["history"][1:], bar])
    state["close"] = dict(
        result=dict(book=new_book, nav=103_050_000, fees=900, slippage=0, repricing=50_000, residual=0),
        payments=dict(claims=new_book["claims"], earned=0, credited=0, sales_net=0),
    )
    return state


class TestCost(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = study()
        cls.results = {(c["model"], c["mode"]): c["result"] for c in cls.report["cases"]}

    def test_exact_published_case_and_reconciliation(self):
        full = self.results["B", "full"]
        self.assertEqual(full["actual_nav"], 999_693_544)
        self.assertEqual(full["benchmark_nav"], 1_000_435_000)
        self.assertEqual((full["gap"], full["fees"], full["slippage"]), (741_456, 231_456, 510_000))
        self.assertEqual(Fraction(full["slippage_bp"]), Fraction(4080, 617))
        for report in self.results.values():
            self.assertEqual(report["gap"], report["benchmark_nav"] - report["actual_nav"])
            self.assertEqual(report["residual"], 0)
            self.assertEqual(report["gap"], sum(r["gap"] for r in report["rows"].values()))
        self.assertEqual(sum(c["above_benchmark"] for c in self.report["cases"]), 6)

    def test_sale_signs_with_partial_confirmation(self):
        result = self.results["H", "half"]
        a, b = (result["rows"][k] for k in ("TEST_A", "TEST_B"))
        self.assertEqual((a["sent"], a["filled"], a["slippage"], a["fill_effect"]), (-2, -1, 10_000, -100_000))
        self.assertEqual((b["sent"], b["filled"], b["slippage"], b["fill_effect"]), (-1, 0, 0, 400_000))
        self.assertEqual(result["fill_effect"], 300_000)
        self.assertEqual(result["rows"]["TEST_E"]["gate_effect"], -5_940_000)

    def test_zero_turnover_still_has_target_gap(self):
        result = self.results["H", "none"]
        self.assertEqual((result["filled_mark_turnover"], result["fees"], result["slippage"]), (0, 0, 0))
        self.assertIsNone(result["slippage_bp"])
        self.assertEqual(Fraction(result["gap_bp"]), Fraction(-507, 10))
        self.assertEqual((result["gap"], result["gate_effect"]), (-5_070_000, -5_270_000))

    def test_nonzero_cash_effect_on_manual_case_and_no_mutation(self):
        state = _cash_limited_case()
        saved = deepcopy(state)
        result = cost(state)
        self.assertEqual(result["rows"]["TEST_C"]["cash_effect"], 50_000)
        self.assertEqual((result["cash_effect"], result["gate_effect"], result["fill_effect"]), (50_000, 0, 0))
        self.assertEqual((result["benchmark_nav"], result["actual_nav"], result["gap"]),
                         (103_100_900, 103_050_000, 50_900))
        self.assertEqual(state, saved)

    def test_earlier_stages_do_not_read_closing_or_prices(self):
        stages = (feed.plan("H"), feed.sold("H", "half"), feed.traded("B", "full"))
        with patch.object(feed, "_doc", side_effect=AssertionError), patch.object(
            feed, "snapshot", side_effect=AssertionError,
        ):
            self.assertTrue(all(cost(s) is None for s in stages))

    def test_missing_confirmation_and_bad_closing_are_distinct(self):
        missing = feed.closed("H", "half")
        del missing["sales"]["sales"]["TEST_A"]
        with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
            cost(missing)
        wrong = feed.closed("H", "half")
        wrong["close"]["result"]["nav"] += 1
        with self.assertRaisesRegex(ValueError, "^STOP"):
            cost(wrong)


if __name__ == "__main__":
    unittest.main()
