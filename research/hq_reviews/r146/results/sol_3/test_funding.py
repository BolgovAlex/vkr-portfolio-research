"""Авторские проверки на вымышленных позициях"""

from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r146 import feed
from api import FEE, FEE_BP, ZERO, funding, funding_for
from run import publish_metric, purchase_metrics, settled_margin, summarize


def scenario(c, x, e, due=ZERO, remaining=Q(3, 4)):
    row = dict(c=c, x=x, e=e, due=due, remaining=remaining)
    plan = feed.size(row)
    wipe = feed.size(row, 1, feed.ONE)["plan"]
    return dict(**row, status=plan["status"], guard=plan["plan"], wipe=wipe)


def two_deadlines():
    return scenario((Q(4, 100), Q(76, 100)), (Q(8, 100), Q(8, 100)), Q(1, 5),
                    due=Q(94, 100), remaining=Q(945, 1000))


class FundingTests(unittest.TestCase):
    def test_zero_margin_plateau_and_both_deadlines(self):
        row = two_deadlines()
        answer = funding(row, 0, True)
        self.assertEqual((answer["status"], answer["scale"]), ("REDUCE", Q(1, 2)))
        self.assertEqual(funding(row, 0, False), answer)
        point = feed.point(row, answer["scale"], FEE_BP, 0)
        self.assertEqual(point["buys"], 0)
        self.assertEqual(point["stock"], Q(8, 100))
        self.assertEqual(point["cash"], Q(91908, 100_000))
        self.assertGreater(feed.point(row, answer["scale"] + Q(1, 10**18), FEE_BP, 0)["buys"], 0)

        self.assertEqual(feed.slacks(row, point, 1, feed.SHOCK, FEE)[:2], (Q(908, 100_000), Q(405, 100_000)))
        self.assertEqual(feed.slacks(row, row["guard"], 1, feed.SHOCK, FEE)[1], ZERO)
        self.assertEqual(funding(row, 50, True)["status"], "SAME")
        wipe = funding_for(row, row["wipe"], 0, True)
        self.assertEqual(wipe["scale"], Q(54, 1000) / Q(15984, 100_000))
        self.assertLess(wipe["scale"], answer["scale"])

    def test_delaying_exit_can_force_liquidation(self):
        row = scenario((ZERO,), (Q(8, 100),), Q(1))
        only_exit = funding(row, 100, False)
        self.assertEqual(only_exit, dict(status="REDUCE", scale=ZERO, margin=-(1 + FEE) * Q(8, 100)))
        at_full = funding(row, 100, True)
        self.assertEqual(at_full, dict(status="SAME", scale=Q(1), margin=row["guard"]["cash"]))

    def test_interior_root_with_commission_on_both_sides(self):
        c = (ZERO, Q(8, 100), Q(1, 100))
        x = (Q(75, 1000), Q(5, 100), Q(6, 100))
        row = scenario(c, x, Q(9, 10))
        answer = funding(row, 50, False)
        rate = (1 - FEE) / 2
        expected = (Q(1, 100) + rate * c[1] + (1 + FEE) * c[2]) / ((1 + FEE) * (x[0] + x[2]) + rate * x[1])
        self.assertEqual((answer["status"], answer["scale"]), ("REDUCE", expected))
        root = feed.point(row, expected, FEE_BP, 0)
        self.assertEqual(settled_margin(root, row["e"], Q(1, 2)), ZERO)

    def test_nearest_deadline_stop_versus_exact_exit(self):
        row = scenario((ZERO,), (Q(1, 25),), Q(1, 2), due=Q(1))
        self.assertEqual(funding(row, 100, True), dict(status="STOP", scale=None, margin=None))
        exact = scenario((ZERO,), (Q(1, 25),), Q(1, 2), due=1 - FEE / 2)
        self.assertEqual(funding(exact, 0, False), dict(status="SAME", scale=ZERO, margin=Q(1, 2)))
        empty = scenario((), (), ZERO)
        self.assertEqual(funding(empty, 0, False), dict(status="SAME", scale=Q(1), margin=Q(1)))

    def test_paired_counts_and_disclosure_at_common_dates(self):
        ample_cash = scenario((ZERO,) * 4, (Q(9, 100),) * 4, ZERO)
        signals = [dict(**row, day=day, book=book, r=object())
                   for book in feed.BOOKS for day, row in enumerate((ample_cash, two_deadlines()))]
        result = summarize(signals, feed, (0, 1))
        base = [r for r in result["comparison"] if r["available_pct"] == 0]
        self.assertEqual([(r["common"], r["buy_both"], r["buy_only_guard"], r["purchase_larger"]) for r in base],
                         [(2, 1, 0, 1)] * 3)
        self.assertTrue(all(v["status"] == "SUPPRESSED" for v in result["metrics"].values()))
        self.assertEqual(publish_metric({i: Q(1, 1000) for i in range(5)}, 9)["status"], "OK")


    def test_suppresses_supported_mean_if_its_difference_is_sparse(self):
        zeros = {i: Q(1, 1000) for i in range(8)}
        full = {**zeros, 3: Q(2, 1000)}
        result = purchase_metrics({0: zeros, 100: full}, 12)
        self.assertEqual(result["zero_proceeds_extra_purchases_pp"]["status"], "OK")
        self.assertEqual(result["full_proceeds_extra_purchases_pp"]["status"], "SUPPRESSED")
        self.assertIsNone(result["full_proceeds_extra_purchases_pp"]["value"])


if __name__ == "__main__":
    unittest.main()
