"""Авторские проверки на вымышленных состояниях"""

from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r147 import feed
from api import FEE, ZERO, funded_vectors, funding
from run import disclosure, summarize


def scenario(c, x, exit_value, due=ZERO, remaining=Q(3, 4)):
    row = dict(c=c, x=x, e=exit_value, due=due, remaining=remaining)
    return dict(**row, **feed.pair(row))


def reversal():
    return scenario((Q(45, 100), Q(45, 100), ZERO), (Q(9, 100), Q(9, 100), Q(4, 100)), Q(9, 100),
                    due=Q(94, 100), remaining=Q(95, 100))


class FundingTests(unittest.TestCase):
    def test_equal_bills_can_reverse_stock_advantage(self):
        row = reversal()
        full = funding(row, 100)
        self.assertGreater(full["clip_stock"], full["ray_stock"])
        self.assertEqual(full["clip_stock"], row["clip"]["stock"])
        self.assertEqual(full["ray_margin"], row["ray"]["cash"])

        blocked = funding(row, 0)
        self.assertEqual(blocked, dict(status="CUT", clip_stock=Q(30, 1001), ray_stock=Q(55, 1001),
                                       clip_margin=ZERO, ray_margin=ZERO))
        for answer in funded_vectors(row, 0).values():
            point = feed.point(row, answer.q)
            self.assertEqual(point["buys"] * (1 + FEE), Q(1, 100))
            self.assertGreaterEqual(min(point["margins"]), 0)

    def test_clip_crosses_sale_boundary_and_saturates(self):
        row = scenario((Q(2, 100), Q(3, 100), ZERO), (Q(3, 100), Q(95, 1000), Q(7, 100)), Q(9, 10))
        answer = funded_vectors(row, 0)["clip"]
        cap = (Q(5, 100) / (1 + FEE) + Q(2, 100)) / 2
        self.assertEqual(answer.q, (Q(3, 100), cap, cap))
        self.assertEqual(answer.parameter, cap)
        self.assertEqual(feed.point(row, answer.q)["sells"], row["e"])
        self.assertEqual(answer.margin, 0)
        self.assertGreater(funded_vectors(row, 50)["clip"].margin, 0)

    def test_zero_cash_keeps_the_right_end_of_zero_margin(self):
        row = scenario((Q(4, 100), Q(76, 100)), (Q(8, 100),) * 2, Q(1, 5))
        result = funded_vectors(row, 0)
        self.assertEqual(result["clip"].parameter, Q(4, 100))
        self.assertEqual(result["ray"].parameter, Q(1, 2))
        for answer in result.values():
            self.assertEqual(answer.q, (Q(4, 100),) * 2)
            self.assertEqual(answer.margin, 0)

    def test_cash_only_stop_and_invalid_percentage(self):
        cash = scenario((), (), Q(1, 2))
        self.assertEqual(funding(cash, 50), dict(status="FULL", clip_stock=ZERO, ray_stock=ZERO,
                                                 clip_margin=Q(1, 2) + (1 - FEE) / 4,
                                                 ray_margin=Q(1, 2) + (1 - FEE) / 4))
        stopped = scenario((), (), Q(1, 2), due=Q(1))
        self.assertEqual(funding(stopped, 100), dict(status="STOP", clip_stock=None, ray_stock=None,
                                                    clip_margin=None, ray_margin=None))
        with self.assertRaises(ValueError):
            funding(cash, True)

    def test_disclosure_accounts_for_reconstructible_residual(self):
        base = [Q(i % 4, 100) for i in range(32)]
        constant = [Q(1)] * len(base)
        almost_known = [v + Q(1, 10) + (Q(1, 1000) if i == 7 else 0) for i, v in enumerate(base)]
        independent = [v + v * v for v in base]
        published = disclosure({0: almost_known, 50: independent, 100: base}, [constant, base], 96)
        self.assertEqual(published["pct_0"]["status"], "SUPPRESSED")
        self.assertIsNone(published["pct_0"]["value_pp"])
        self.assertEqual(published["pct_50"]["status"], "OK")

    def test_counts_reversal_on_common_basis(self):
        active = reversal()
        stopped = scenario((), (), Q(1, 2), due=Q(1))
        rows = [dict(**case, day=day, book=book, ready=bool(day == 0), r=object())
                for book in feed.BOOKS for day, case in enumerate((active, stopped))]
        report = summarize(rows, feed, (0, 1))
        self.assertEqual(report["dates"], 2)
        for row in report["funding"]:
            self.assertEqual((row["common"], row["stop"]), (1, 1))
            self.assertEqual(row["sign_reversed"], int(row["available_pct"] == 0))
            self.assertEqual(row["buy_both"], 1)
        self.assertEqual(report["change_from_full"]["pct_0"]["status"], "SUPPRESSED")


if __name__ == "__main__":
    unittest.main()
