"""Вымышленные точные примеры, без чтения исторического потока"""

import sys
import unittest
from fractions import Fraction as Q
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r146 import feed
from r146.results.astra.api import certificate
from r146.results.astra.run import SIGNAL, inspect


def five(due, later, scale=Q(1)) -> dict:
    # Старые и предложенные позиции по 6% каждая, продажа только при сокращении
    x = (Q("0.06"),) * 5
    history = (4 * due / 3, 4 * later / 3) + (Q(1),) * 10
    row = dict(history=history, due=due, remaining=later, c=x, x=x, e=Q(0))
    wipe_scale = (Q("0.9997") - max(due, later)) / Q("0.2997")
    return dict(**row, cap=feed.point(row, Q(1), 10), guard=feed.point(row, scale, 10),
                wipe=feed.point(row, wipe_scale, 10), status="FULL" if scale == 1 else "CUT")


class TestCertificate(unittest.TestCase):
    def test_equal_largest_and_order(self):
        row = five(Q("0.88"), Q("0.75"))
        result = certificate(row)
        self.assertEqual(result, dict(status="FULL", due_slack=Q(0),
                                     remaining_slack=Q("0.12982"), early_reject=True))
        self.assertIsInstance(result["due_slack"], Q)
        self.assertIsInstance(result["remaining_slack"], Q)
        self.assertEqual(inspect(row)["category"], "due_only")
        # При переносе высокой оценки в более поздний срок та же полная цель не проходит
        later = five(Q("0.75"), Q("0.88"), Q(665, 666))
        self.assertEqual(inspect(later)["category"], "remaining_only")
        self.assertLess(feed.slacks(later, later["cap"], 1, Q(1, 4), Q(1, 1000))[1], 0)
        self.assertFalse(certificate(later)["early_reject"])

    def test_early_equality_and_strict_reject(self):
        net = Q("0.87982")
        self.assertFalse(certificate(five(net, Q("0.75")))["early_reject"])
        positive = certificate(five(net + Q(1, 10**18), Q("0.75")))
        self.assertGreater(positive["due_slack"], 0)
        self.assertTrue(positive["early_reject"])

    def test_both_deadlines_bind(self):
        row = five(Q("0.93985"), Q("0.93976"), Q(1, 2))
        self.assertEqual(inspect(row)["category"], "both")
        self.assertTrue(certificate(row)["early_reject"])

    def test_no_due_and_zero_residual(self):
        for x in ((), (Q("0.08"),)):
            row = dict(x=x, c=x, e=Q(0), due=Q(0), remaining=Q("0.75"),
                       history=(Q(1),), status="FULL")
            plan = feed.point(row, Q(1), 10)
            signal = dict(**row, cap=plan, guard=plan, wipe=plan)
            self.assertEqual(certificate(signal)["due_slack"], plan["cash"])
            self.assertTrue(inspect(signal)["no_residual"])
            self.assertFalse(certificate(signal)["early_reject"])

    def test_stop_and_signal_only(self):
        self.assertNotIn("r", SIGNAL)
        self.assertEqual(certificate(dict(status="STOP", guard=None)),
                         dict(status="STOP", due_slack=None, remaining_slack=None, early_reject=None))
        with self.assertRaises(ValueError):
            certificate(dict(status="CUT", guard=None))
        row = five(Q("0.75"), Q("0.75"))
        minimal = {k: row[k] for k in ("status", "guard", "x", "due", "remaining")}
        self.assertEqual(certificate(minimal), certificate(row))

    def test_repeating_one_month_assumption_is_unsafe(self):
        # Если первый месяц без изменений, повтор такого же плана снова пройдет мягкую проверку
        row = five(Q("0.75"), Q("0.75"))
        self.assertGreater(certificate(row)["remaining_slack"], 0)
        self.assertEqual(inspect(row)["wipe"], "CUT")
        self.assertLess(row["guard"]["cash"], row["remaining"])
        self.assertEqual(row["wipe"]["cash"], row["remaining"])


if __name__ == "__main__":
    unittest.main()
