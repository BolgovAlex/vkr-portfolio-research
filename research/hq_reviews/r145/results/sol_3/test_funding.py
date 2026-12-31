"""Авторские проверки на вымышленных состояниях"""

from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r145 import feed
from api import FEE, ZERO, funding
from run import public_average, summarize


def scenario(c, x, e, D=Q(3, 4)):
    row = dict(c=c, x=x, e=e, D=D)
    return dict(**row, raw=feed.point(row, Q(1)), guard=feed.protect(row, D))


class FundingTests(unittest.TestCase):
    def test_zero_cash_plateau_ends_at_first_purchase(self):
        row = scenario((Q(4, 100), Q(76, 100)), (Q(8, 100), Q(8, 100)), Q(1, 5))
        answer = funding(row, 0, True)
        self.assertEqual(answer, dict(status="REDUCE", scale=Q(1, 2), margin=-(1 + FEE) * Q(4, 100)))
        self.assertEqual(funding(row, 50, True)["status"], "SAME")
        at_root = feed.point(row, answer["scale"])
        self.assertEqual(at_root["buys"], ZERO)
        self.assertGreater(feed.point(row, answer["scale"] + Q(1, 10**18))["buys"], ZERO)
        self.assertEqual(funding(row, 0, False), answer)

    def test_hidden_exit_can_leave_only_liquidation(self):
        row = scenario((ZERO,), (Q(8, 100),), Q(1))
        hidden = funding(row, 100, False)
        released = funding(row, 100, True)
        self.assertEqual(hidden, dict(status="REDUCE", scale=ZERO, margin=-(1 + FEE) * Q(8, 100)))
        self.assertEqual(released, dict(status="SAME", scale=Q(1), margin=row["guard"]["plan"]["cash"]))

    def test_interior_root_with_sale_and_purchase_fees(self):
        c = (ZERO, Q(8, 100), Q(1, 100))
        x = (Q(75, 1000), Q(5, 100), Q(6, 100))
        row = scenario(c, x, Q(9, 10))
        answer = funding(row, 50, False)
        rate = (1 - FEE) / 2
        expected = (Q(1, 100) + rate * c[1] + (1 + FEE) * c[2]) / ((1 + FEE) * (x[0] + x[2]) + rate * x[1])
        self.assertEqual((answer["status"], answer["scale"]), ("REDUCE", expected))
        root = feed.point(row, expected)
        self.assertEqual(root["cash"], (1 - FEE) * (root["sells"] + row["e"]) / 2)
        self.assertGreaterEqual(root["cash"], row["D"])

    def test_stop_and_empty_full_plan(self):
        stopped = scenario((), (), Q(1, 2), Q(1))
        self.assertEqual(funding(stopped, 100, True), dict(status="STOP", scale=None, margin=None))
        cash = scenario((), (), Q(1, 2))
        self.assertEqual(funding(cash, 0, False), dict(status="SAME", scale=Q(1), margin=Q(1, 2)))

    def test_common_admitted_base_and_distinct_month_support(self):
        raw_shortage = scenario((Q(5, 100),) * 4 + (Q(60, 100),),
                               (Q(95, 1000),) * 4 + (ZERO,), Q(1, 5), Q(85, 100))
        only_cash = scenario((ZERO,), (Q(8, 100),), Q(1))
        rows = [dict(**s, day=d, book=b, ready=True, r=object(), g=object())
                for b in feed.BOOKS for d, s in enumerate((raw_shortage, only_cash))]
        report = summarize(rows, feed, (0, 1))
        by_case = {(r["book"], r["available_pct"], r["allow_exit"]): r for r in report["funding"]}
        for book in feed.BOOKS:
            base = by_case[book, 0, True]
            delayed = by_case[book, 100, False]
            self.assertEqual((base["raw_fail_admitted"], base["cured_by_guard"], base["reduce_zero"]), (2, 1, 1))
            self.assertEqual((delayed["cured_by_guard"], delayed["reduce_zero"]), (0, 1))
        self.assertTrue(all(v["status"] == "SUPPRESSED" for v in report["metrics"].values()))
        self.assertEqual(public_average({i: Q(1, 100) for i in range(5)}, 9)["status"], "OK")


if __name__ == "__main__":
    unittest.main()
