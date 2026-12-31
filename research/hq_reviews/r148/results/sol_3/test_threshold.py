"""Авторские проверки на вымышленных суммах"""

from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r148 import feed
from api import FEE, ZERO, threshold
from run import disclosure, summarize, unique_full


def synthetic(a, exit_value, *, c=None, due=ZERO, remaining=Q(3, 4), q=None):
    if c is None:
        c = (ZERO,) * len(a)
    row = dict(a=a, x=a, c=c, e=exit_value, due=due, remaining=remaining, status="FULL" if q is None else "CUT")
    target = a if q is None else q
    best = feed.point(row, target, 100)
    plans = {}
    share = threshold(dict(**row, plans={100: {"best": best}}))["share"]
    for pct in feed.LEVELS:
        # Заранее заданные вымышленные строки, без поиска нового плана
        selected = target if share <= Q(pct, 100) else (ZERO,) * len(a)
        point = feed.point(row, selected, pct)
        plans[pct] = dict(best=point, clip=point, ray=point, winner="ray")
    return dict(**row, clip=best, ray=best, plans=plans)


class ThresholdTests(unittest.TestCase):
    def test_zero_receipts_and_unpayable_input(self):
        cash = synthetic((Q(1, 20),), ZERO)
        self.assertEqual(threshold(cash), dict(status="OK", needed=ZERO, share=ZERO))
        self.assertEqual(cash["plans"][100]["best"]["sells"], ZERO)
        bad_plan = dict(c=(Q(1),), e=ZERO, plans={100: {"best": dict(buys=Q(1, 20), sells=ZERO)}})
        self.assertEqual(threshold(bad_plan), dict(status="STOP", needed=None, share=None))
        self.assertEqual(threshold(dict(plans={100: None})), dict(status="STOP", needed=None, share=None))

    def test_fee_itself_creates_positive_need(self):
        row = synthetic((Q(1, 20),) * 4, Q(4, 5))
        answer = threshold(row)
        self.assertEqual(answer, dict(status="OK", needed=Q(1, 5000), share=Q(1, 3996)))
        self.assertEqual(row["plans"][100]["best"]["buys"], 1 - row["e"])
        self.assertEqual(answer["needed"] / (1 - FEE), Q(1, 4995))
        self.assertTrue(unique_full(row, row["plans"][100]["best"]))

    def test_exact_half_boundary_in_from_signal_plans(self):
        F = Q(1, 10)
        sells = 1 - F
        buys = (F + (1 - FEE) * sells / 2) / (1 + FEE)
        row = synthetic((buys / 8,) * 8, sells)
        self.assertEqual(threshold(row)["share"], Q(1, 2))
        self.assertEqual(row["plans"][50]["best"]["free"], ZERO)
        self.assertGreaterEqual(min(row["plans"][50]["best"]["margins"]), 0)
        rows = [dict(**row, book=b, day=0, ready=True) for b in feed.BOOKS]
        report = summarize(rows, feed, (0,))
        for record in report["thresholds"]:
            self.assertEqual((record["to_half"], record["full_at_half"], record["new_full_at_half"]),
                             (1, 1, 1))
        self.assertEqual(report["global_threshold"], "OK")

    def test_unique_maximum_cannot_save_purchase_fee_by_raising_high(self):
        a = (Q(9, 100), Q(9, 100), Q(4, 100))
        held = (Q(45, 100), Q(45, 100), ZERO)
        high = Q(4901, 100_000) / Q(15005, 10_000)
        row = synthetic(a, Q(9, 100), c=held, due=Q(94, 100), remaining=Q(95, 100), q=(high,) * 3)
        best = row["plans"][100]["best"]
        self.assertEqual(best["margins"][1], ZERO)
        self.assertTrue(unique_full(row, best))

        shift = high / 10
        competitor = feed.point(row, (high + shift, high, high - shift), 100)
        self.assertEqual(competitor["stock"], best["stock"])
        self.assertEqual(best["cost"] - competitor["cost"], 2 * FEE * shift)
        self.assertLess(competitor["margins"][1], 0)
        interior = feed.point(row, (high / 2,) * 3, 100)
        self.assertFalse(unique_full(row, interior))

    def test_sparse_complement_is_suppressed_even_with_two_supported_sums(self):
        net = [Q(1 + i % 4, 100) for i in range(32)]
        before = [Q(5, 1000) + (Q(1, 1000) if i == 7 else 0) for i in range(32)]
        answer = disclosure(net, before, [[Q(1)] * len(net)], 96)
        self.assertEqual(answer["net_need_pct"]["status"], "OK")
        self.assertEqual(answer["buy_fee_addition_pp"]["status"], "SUPPRESSED")
        self.assertIsNone(answer["buy_fee_addition_pp"]["value"])


if __name__ == "__main__":
    unittest.main()
