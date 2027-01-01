from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r164 import feed
from r164.results.sol_4 import demo
from r164.results.sol_4.api import _violations, execution


def example(weights, exit_sale):
    item = dict(c=(0.0,) * len(weights), e=exit_sale, x=weights, fee=0.0)
    return feed.decision(item)[0]


class ExecutionTests(unittest.TestCase):
    def test_direction_and_weight_failures_overlap_without_cash_failure(self):
        full_limits = example((0.1,) * 8, 0.85)
        direction_only = example((0.09,) * 7, 0.85)
        no_second = example((), 0.63)
        rows = tuple({"books": dict.fromkeys(feed.BOOKS, entry)}
                     for entry in (full_limits, direction_only, no_second))

        counts = execution(rows)["H"]["10"]
        self.assertEqual(counts, dict(delayed=2, pending=2, cash=0, direction=2, issue=1, total=1))
        plan = full_limits["plans"][10]["split"]
        self.assertEqual(_violations(full_limits, plan, 10, 10), (False,) * 4)
        self.assertEqual(_violations(full_limits, plan, 10, 11), (False, True, True, True))
        plan = no_second["plans"][10]["split"]
        self.assertEqual(_violations(no_second, plan, 10, 11), (False,) * 4)

    def test_demo_accepts_boundary_and_stops_before_above_limit_purchase(self):
        package = demo.plan()
        paid = demo.simulate(package.sales, True, 10)
        stopped = demo.simulate(package.sales, True, 11)
        self.assertEqual(paid["status"], "DONE")
        self.assertEqual(paid["weights"], demo.WEIGHTS)
        self.assertEqual(paid["nav"], package.nav)
        self.assertEqual(paid["first_paid"], demo.START_CASH)
        self.assertEqual(stopped["status"], "STOP")
        self.assertEqual(stopped["first"], paid["first"])
        self.assertEqual(stopped["second"], demo.ZERO)
        self.assertEqual(stopped["second_paid"], 0)

        hypothetical_debit = paid["second_paid"] * Q(10_011, 10_010)
        self.assertLess(hypothetical_debit, stopped["cash"])
        hypothetical_nav = paid["nav"] - (hypothetical_debit - paid["second_paid"])
        self.assertGreater(paid["holdings"][0] * demo.MARKS[0], hypothetical_nav / 10)

    def test_demo_preserves_confirmations_through_partial_sale_and_delay(self):
        package = demo.plan()
        partial = demo.simulate((0, 0, 46), False, 10)
        self.assertEqual(partial["status"], "STOP")
        self.assertEqual(partial["holdings"], (0, 2, 1))
        self.assertEqual(partial["first"], demo.ZERO)
        self.assertEqual(partial["second"], demo.ZERO)
        self.assertEqual(partial["pending"], Q("919.08"))

        delayed = demo.simulate(package.sales, False, 10)
        self.assertEqual(delayed["status"], "WAIT")
        self.assertEqual(delayed["first"], package.first)
        self.assertGreater(delayed["pending"], 0)
        self.assertEqual(delayed["second"], demo.ZERO)

        unknown = demo.simulate(package.sales, True, None)
        self.assertEqual(unknown["status"], "UNKNOWN")
        self.assertEqual(unknown["pending"], 0)
        self.assertEqual(unknown["second"], demo.ZERO)


if __name__ == "__main__":
    unittest.main()
