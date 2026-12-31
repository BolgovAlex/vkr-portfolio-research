from fractions import Fraction as Q
import unittest

from api import compare
from disclosure import EPS, safe
from run import counts, feed, observe


class CompareTests(unittest.TestCase):
    def test_zero_cash_can_retain_without_buying(self):
        row = feed.prepare(dict(
            book="H", day="s", end="e", ready=True, history=(Q(100),),
            c=(Q(1, 10),) * 4 + (Q(0),) * 4,
            e=Q(3, 5), x=(Q(7, 100),) * 8, D=Q(3, 4),
        ))
        self.assertEqual(row["plans"][0]["best"]["free"], 0)
        self.assertEqual(row["plans"][0]["best"]["buys"], 0)
        self.assertEqual(
            compare(row, 0), dict(status="OK", extra=Q(7, 25), missing=Q(7, 25), winner="ray")
        )
        self.assertEqual(compare(row, 50)["missing"], 0)
        self.assertEqual(compare(row, 100)["missing"], 0)
        measured = observe(row, 0)
        self.assertEqual(measured["retained_gain_pp"], Q(7, 25))
        self.assertEqual(measured["buy_gain_pp"], 0)
        self.assertEqual(counts([measured])["gains_without_more_buying"], 1)

    def test_strict_reversal_threshold(self):
        def plan(stock):
            return dict(stock=stock, q=(stock,), buys=Q(0), cost=Q(0))

        full = dict(clip=plan(Q(1, 5)), ray=plan(Q(1, 5) - 2 * EPS), best=plan(Q(1, 5)), winner="clip")
        for gap, expected in ((EPS, False), (2 * EPS, True)):
            ray = Q(1, 10) + gap
            now = dict(clip=plan(Q(1, 10)), ray=plan(ray), best=plan(ray), winner="ray")
            row = dict(c=(Q(1, 2),), plans={0: now, 100: full})
            measured = observe(row, 0)
            self.assertEqual(measured["reversal"], expected)
            self.assertEqual(counts([measured])["reversal_equal_to_winner"], int(expected))

    def test_stop_precedes_plan_values(self):
        self.assertEqual(
            compare({"plans": {0: None, 100: None}}, 0),
            dict(status="STOP", extra=None, missing=None, winner=None),
        )
        with self.assertRaises(ValueError):
            compare({}, False)

    def test_recoverable_small_difference(self):
        one = (Q(1),) * 32
        sparse = tuple(Q(1) if i in (0, 5, 12, 31) else Q(0) for i in range(len(one)))
        self.assertFalse(safe(tuple(a + b for a, b in zip(one, sparse, strict=True)), [one]))
        self.assertFalse(safe(tuple(2 * a + b for a, b in zip(one, sparse, strict=True)), [one]))
        self.assertTrue(safe(tuple(Q(i, 100) for i in range(len(one))), [one]))


if __name__ == "__main__":
    unittest.main()
