"""Авторские проверки парной потери и опасных границ"""

from fractions import Fraction
from itertools import combinations_with_replacement
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r202 import feed
from r202.results.sol_1 import api


def _case(d=1):
    return dict(
        shares=100, d=d, mid2=20_000, p0=10_000, safe=10_003 if d == 1 else 9_997,
        cap=3, q0=0, g0=0, lo=2, hi=4, visible_hi=4,
        blocks=[[4, 12, 1, 6]],
    )


class PairedLossTest(unittest.TestCase):
    def test_exact_extrema_with_both_orders_and_interior_quantity(self):
        for d in (1, -1):
            c = _case(d)
            for adverse in (5, 8):
                with self.subTest(d=d, adverse=adverse):
                    next_mid2 = c["mid2"] + d * 2 * adverse
                    possible = []
                    for row in combinations_with_replacement(range(1, 7), 4):
                        if sum(row) != 12:
                            continue
                        accepted = [x for x in row if x <= c["cap"]]
                        q = len(accepted)
                        gross = q * c["p0"] + d * sum(accepted)
                        delta = Fraction(sum(accepted) - q * adverse) + Fraction(3 * gross, 10_000)
                        possible.append((delta, q, gross))
                    low = min(possible)
                    high = min((-delta, q, gross) for delta, q, gross in possible)
                    result = api.compare(c, next_mid2)
                    self.assertEqual(Fraction(result["delta_lo_cents"]), low[0])
                    self.assertEqual(Fraction(result["delta_hi_cents"]), -high[0])
                    self.assertEqual(result["min_at"], dict(q=low[1], gross=low[2]))
                    self.assertEqual(result["max_at"], dict(q=high[1], gross=high[2]))
                    self.assertEqual(result["order"], "BOTH" if adverse == 5 else "WIN")
                    if adverse == 8:
                        self.assertEqual(result["min_at"]["q"], 3)

    def test_exact_budget_contact_with_zero_fill(self):
        c = dict(_case(), lo=0, hi=0, visible_hi=0, blocks=[])
        at = api.compare(c, 20_020)
        after = api.compare(c, 20_021)
        self.assertEqual((at["base_bp"], at["safe_hi_bp"], at["status"]), ("10", "10", feed.PASS))
        self.assertEqual((after["base_bp"], after["safe_lo_bp"], after["status"]), ("21/2", "21/2", feed.FAIL))
        self.assertEqual(after["order"], "EQUAL")

    def test_no_mark_even_if_all_shares_are_filled(self):
        c = dict(
            _case(), q0=100, g0=1_000_000, lo=100, hi=100, visible_hi=100, blocks=[],
            amount_lo_micros=10_003_000_000, amount_hi_micros=10_003_000_000,
        )
        with patch.object(feed, "cost", side_effect=AssertionError("нет следующей отметки")):
            result = api.compare(c, None)
        self.assertEqual(result["panel"], "NO_MARK")
        self.assertEqual(result["base_gross"], 1_000_000)
        self.assertEqual(result["safe_amount_lo_micros"], 10_003_000_000)
        self.assertIsNone(result["status"])
        self.assertIsNone(result["delta_hi_bp"])

    def test_main_counts_and_named_crossing(self):
        result = api.study()
        summary = result["summary"]
        self.assertEqual(len(result["cases"]), 864)
        self.assertEqual(summary["no_mark"], {"slices": 72, "tasks": 24})
        self.assertEqual(
            summary["all_delays"]["overall"],
            {"n": 264, "order": {"WIN": 26, "LOSS": 44, "EQUAL": 171, "OTHER": 23}},
        )
        self.assertEqual(summary["paired"]["overall"]["budget_transitions"]["FAIL->PASS"], 37)
        self.assertEqual(summary["paired"]["overall"]["order"]["BOTH"], 0)
        case = result["cases"]["AMZN-37800-BUY-500-0"]
        self.assertEqual((case["base_status"], case["status"]), (feed.FAIL, feed.PASS))
        self.assertEqual(case["delta_lo_cents"], "-1641703/50")
        self.assertEqual(case["delta_lo_bp"], "-469058/15995")


if __name__ == "__main__":
    unittest.main()
