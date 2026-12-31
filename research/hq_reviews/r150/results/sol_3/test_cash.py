"""Авторские проверки на вымышленных ценах и остатках"""

from fractions import Fraction as Q
from itertools import product
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r150 import feed
from api import FEE, ZERO, cash
from run import indicators, summarize, write


def fixture():
    q = (Q(4, 100), Q(4, 100), Q(2, 100))
    src = dict(
        book="H", day="TEST", ready=True, history=(Q(1000),),
        c=(Q(81, 1000), Q(82, 1000), ZERO), e=Q(81998, 100000),
        due=Q(3, 4), remaining=Q(3, 4),
        plans={0: dict(best=dict(q=q), simple=dict(q=q))},
    )
    marks = ((Q(40), "OK"), (Q(40), "OK"), (Q(20), "OK"))
    return src, marks


class CashTests(unittest.TestCase):
    def test_exact_purchase_reserve_and_locked_residue(self):
        row = feed.prepare(*fixture())
        result = cash(row, "K")
        self.assertEqual(row["m"], (2, 2, 0))
        self.assertEqual(row["plans"]["K"]["n"], (1, 1, 1))
        self.assertEqual(result["free"], ZERO)
        self.assertEqual(result["locked"], -Q(3, 1000))
        self.assertTrue(result["exit_required"])
        self.assertGreaterEqual(min(feed.scores(row, row["plans"]["K"]["n"]).values()), 0)
        counts = indicators(feed, row, "K")
        self.assertTrue(counts["locked_cash_loss"] and counts["locked_robust_loss"])
        self.assertTrue(counts["exit_required_robust_pass"])

    def test_all_independent_sale_outcomes_use_fees_on_executed_shares(self):
        row = feed.prepare(*fixture())
        result = cash(row, "J")
        cash_by_fill = []
        for unpaid_first, unpaid_second in product((0, 1), repeat=2):
            new_stock = (2 + unpaid_first + unpaid_second) * Q(4, 100) + Q(2, 100)
            executed_sales = (2 - unpaid_first - unpaid_second) * Q(4, 100)
            fee = FEE * (row["e"] + executed_sales + Q(2, 100))
            cash_by_fill.append(1 - fee - new_stock)
        self.assertEqual(result["settled"], max(cash_by_fill))
        self.assertEqual(result["short_settled"], min(cash_by_fill))
        self.assertEqual(result["settled"] - result["short_settled"], Q(8, 100) * (1 - FEE))

    def test_other_integer_target_and_wrong_early_credit(self):
        row = feed.prepare(*fixture())
        original = cash(row, "K")
        larger = cash(row, "K", (1, 1, 2))
        smaller = cash(row, "K", (1, 1, 0))
        self.assertEqual(larger["free"], -Q(2002, 100000))
        self.assertEqual(smaller["free"], Q(2002, 100000))
        self.assertGreater(larger["free"] + (1 - FEE) * row["e"], 0)
        self.assertEqual(larger["free"] - original["free"], larger["settled"] - original["settled"])
        self.assertEqual(larger["free"] - original["free"], larger["short_settled"] - original["short_settled"])

    def test_partial_and_blocked_states_preserve_unknowns(self):
        src, marks = fixture()
        partial = feed.prepare(src, (*marks[:2], (None, "NO_PATH")))
        self.assertEqual(partial["plans"]["K"]["status"], "PARTIAL")
        self.assertEqual(cash(partial, "K")["free"], Q(2002, 100000))
        self.assertTrue(indicators(feed, partial, "K")["reserve_equal"])
        with self.assertRaisesRegex(ValueError, "MISSING_MARK"):
            cash(partial, "K", (1, 1, 1))
        unknown = feed.prepare(src, ((None, "NO_PATH"), *marks[1:]))
        self.assertIsNone(cash(unknown, "J"))
        self.assertIsNone(cash(feed.prepare(dict(src, ready=False), marks), "J"))
        self.assertIsNone(cash(feed.prepare(dict(src, plans={0: None}), marks), "J"))

    def test_partial_pair_does_not_enter_primary_denominator(self):
        src, marks = fixture()
        q = src["plans"][0]["simple"]["q"]
        partial_src = dict(src, plans={0: dict(best=dict(q=q), simple=dict(q=(*q[:2], ZERO)))})
        rows = [feed.prepare(dict(source, book=b, day=d), values)
                for b in feed.BOOKS for d, (source, values) in enumerate(
                    ((src, marks), (partial_src, (*marks[:2], (None, "NO_PATH"))))
                )]
        result = summarize(rows, feed, (0, 1))
        self.assertEqual([(r["full_pairs"], r["sale_pairs"]) for r in result["pairs"]], [(1, 1)] * 3)
        primary = [r for r in result["cash_checks"] if r["scope"] == "FULL_SALE_PAIR"]
        self.assertTrue(all(r["cases"] == r["locked_robust_loss"] == 1 for r in primary))
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp)
            write(out, result)
            saved = json.loads((out / "summary.json").read_text())
            self.assertEqual(saved["publication"], "COUNTS_ONLY")
            for key, labels in (("scope", ("book", "arm")), ("pairs", ("book",)),
                                ("cash_checks", ("book", "arm", "scope"))):
                for record in saved[key]:
                    self.assertTrue(all(type(v) is int and v >= 0 for k, v in record.items() if k not in labels))


if __name__ == "__main__":
    unittest.main()
