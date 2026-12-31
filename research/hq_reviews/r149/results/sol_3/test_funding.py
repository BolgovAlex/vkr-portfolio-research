"""Авторские проверки на вымышленных состояниях"""

from fractions import Fraction as Q
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r149 import feed
from api import FEE, ZERO, funding, share_needed, unique_full
from run import inspect_pair, summarize, write


def synthetic(a, c, e, *, due=ZERO, remaining=Q(3, 4), full_q=None, alternatives=None):
    row = dict(a=a, c=c, e=e, due=due, remaining=remaining)
    full = feed.point(row, a if full_q is None else full_q, 100)
    plans = {}
    alternatives = {} if alternatives is None else alternatives
    for pct in feed.LEVELS:
        simple = feed.trim(row, full, pct)
        best = feed.point(row, alternatives.get(pct, simple["q"]), pct)
        plans[pct] = dict(best=best, simple=simple)
    return dict(**row, plans=plans)


def half_example():
    a = (Q(3, 40),) * 10
    c = (Q(1, 10),) + (ZERO,) * 9
    h = Q(292, 4353)
    received = Q(999, 2002)
    more_held = a[0]
    buys = received * (1 - more_held)
    return synthetic(a, c, Q(9, 10), remaining=Q(78, 100), full_q=(h,) * 10,
                     alternatives={0: (more_held,) + (ZERO,) * 9, 50: (more_held,) + (buys / 9,) * 9})


class FundingTests(unittest.TestCase):
    def test_exact_half_boundary_for_both_plans(self):
        opening = Q(1, 10)
        sells = 1 - opening
        buys = (opening + (1 - FEE) * sells / 2) / (1 + FEE)
        a = (buys / 8,) * 8
        row = synthetic(a, (ZERO,) * 8, sells)
        self.assertEqual(funding(row), dict(required_k=Q(1, 2), required_j=Q(1, 2), same_half=True))
        self.assertEqual(row["plans"][50]["simple"]["factor"], 1)
        self.assertEqual(row["plans"][50]["simple"]["free"], 0)

    def test_zero_receipts_exit_and_stop_are_distinct(self):
        cash_buy = synthetic((Q(1, 20),), (ZERO,), ZERO)
        cash_exit = synthetic((), (), Q(1, 2))
        for row in (cash_buy, cash_exit):
            self.assertEqual(funding(row), dict(required_k=ZERO, required_j=ZERO, same_half=True))
        self.assertIsNone(funding(dict(plans={100: None})))
        with self.assertRaisesRegex(ValueError, "FULL_FUNDING"):
            share_needed(ZERO, Q(1, 20), ZERO)

    def test_smaller_sales_and_smaller_purchases_at_half(self):
        row = half_example()
        full = row["plans"][100]["best"]
        self.assertEqual(full["margins"][1], 0)
        self.assertTrue(unique_full(row["a"], full))
        answer = funding(row)
        self.assertEqual(answer["required_k"], answer["required_j"])
        self.assertGreater(answer["required_j"], Q(1, 2))
        self.assertFalse(answer["same_half"])

        at_zero = inspect_pair(row, 0, full, ZERO, answer)
        self.assertEqual(at_zero[0], ZERO)
        self.assertEqual(at_zero[1], at_zero[2])
        at_half = inspect_pair(row, 50, full, ZERO, answer)
        saved_buy, saved_sale, gap, saved_fee = at_half
        self.assertGreater(saved_buy, 0)
        self.assertEqual(saved_buy, Q(999, 2002) * saved_sale)
        self.assertEqual(gap, saved_sale - saved_buy)
        self.assertEqual(saved_fee, FEE * (saved_sale + saved_buy))
        self.assertLess(gap, at_zero[2])

    def test_fixed_plan_threshold_when_unique_maximum_is_uncertified(self):
        row = synthetic((Q(9, 100), Q(9, 100), Q(4, 100)), (Q(45, 100), Q(45, 100), ZERO),
                        Q(9, 100), full_q=(Q(3, 100),) * 3)
        answer = funding(row)
        self.assertGreater(answer["required_k"], 0)
        self.assertIsNone(answer["required_j"])

    def test_summary_contains_counts_without_individual_thresholds(self):
        example = half_example()
        rows = [dict(**example, book=book, day=0, ready=True) for book in feed.BOOKS]
        result = summarize(rows, feed, (0,))
        for row in result["transitions"]:
            self.assertEqual((row["common"], row["smaller_at_half"], row["closed_at_full"]), (1, 1, 1))
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp)
            write(out, result)
            saved = json.loads((out / "summary.json").read_text())
            self.assertEqual(saved["publication"], "COUNTS_ONLY")
            for key, labels in (("thresholds", ("book", "scope")),
                                ("mechanism", ("book",)), ("transitions", ("book",))):
                for record in saved[key]:
                    self.assertTrue(all(type(v) is int and v >= 0 for k, v in record.items() if k not in labels))
            self.assertNotIn(str(funding(example)["required_k"]), (out / "summary.json").read_text())


if __name__ == "__main__":
    unittest.main()
