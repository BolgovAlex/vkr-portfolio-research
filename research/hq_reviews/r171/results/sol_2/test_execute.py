import copy
from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r171 import feed
from r171.results.sol_2 import account, app
from r171.results.sol_2.api import execute


class ExecutionTests(unittest.TestCase):
    def setUp(self):
        self.plan, self.paths = app.sample()
        self.sold = account.confirm_sales(
            self.plan, account.initial(self.plan), self.plan.gross_sales,
        )

    def full(self, state):
        state = account.submit(self.plan, state)
        return account.confirm(self.plan, state, state.pending.key, Q(1))

    def test_exact_credit_and_separate_final_cancellation(self):
        plan = self.plan
        first = self.full(self.full(self.sold))
        due = (1 - feed.F) * plan.gross_sales
        self.assertEqual((first.cash, first.due, first.next_action), (0, due, "WAIT_CREDIT"))
        with self.assertRaises(ValueError):
            account.submit(plan, first)
        with self.assertRaises(ValueError):
            account.credit(plan, first, due / 2)
        credited = account.credit(plan, first, due)
        self.assertEqual((credited.cash, credited.due), (due, 0))
        with self.assertRaises(ValueError):
            account.credit(plan, credited, due)

        last = account.submit(plan, self.full(credited))
        key = last.pending.key
        with self.assertRaises(ValueError):
            account.confirm(plan, last, (0, key[1]), Q(1))
        half = account.confirm(plan, last, key, Q(1, 2))
        value = last.pending.size / 2
        self.assertEqual(half.cash, last.cash - (1 + feed.F) * value)
        self.assertEqual(half.fee, last.fee + feed.F * value)
        self.assertEqual(half.positions[key[1]], last.positions[key[1]] + value)
        self.assertEqual(half.next_action, "WAIT_REMAINDER")
        with self.assertRaises(ValueError):
            account.confirm(plan, half, key, Q(1, 2))
        with self.assertRaises(ValueError):
            account.submit(plan, half)

        stopped = account.cancel(half, key)
        self.assertEqual((stopped.cash, stopped.fee, stopped.positions, stopped.due),
                         (half.cash, half.fee, half.positions, half.due))
        self.assertEqual(stopped.next_action, "STOP")
        with self.assertRaises(ValueError):
            account.submit(plan, stopped)
        with self.assertRaises(ValueError):
            account.confirm(plan, stopped, key, Q(1))

        completed = account.confirm(plan, half, key, Q(1))
        self.assertEqual((completed.next_action, completed.positions), ("COMPLETE", plan.target))
        total_buys = sum(sum(size for _, size in leg) for leg in plan.orders)
        self.assertEqual(completed.cash, due - (1 + feed.F) * (total_buys / 2))
        self.assertEqual(completed.fee, feed.F * (plan.gross_sales + total_buys))

    def test_credit_after_cancellation_preserves_stop(self):
        plan = self.plan
        submitted = account.submit(plan, self.sold)
        self.assertEqual(submitted.next_action, "WAIT_CONFIRMATION")
        with self.assertRaises(ValueError):
            account.credit(plan, submitted, submitted.due)
        half = account.confirm(plan, submitted, submitted.pending.key, Q(1, 2))
        cancelled = account.cancel(half, half.pending.key)
        paid = account.credit(plan, cancelled, cancelled.due)
        self.assertEqual((paid.next_action, paid.due), ("STOP", 0))
        self.assertEqual(paid.cash, half.cash + half.due)
        self.assertEqual(paid.positions, half.positions)
        self.assertEqual(paid.fee, half.fee)
        with self.assertRaises(ValueError):
            account.submit(plan, paid)

    def test_execution_uses_supplied_indices_and_refuses_whole_package(self):
        plan = self.plan
        b = feed.previous.frame(plan.before, plan.exiting, plan.target)
        good = {"status": "ROUTE", "order": [1, 0]}
        b.update(status="PROP", chosen=b["prop"], route={"status": "ROUTE", "legs": [good, good]})
        stage = feed.Stage(b, self.paths, 0)
        self.assertEqual(stage.order, (0, 1))
        self.assertGreater(app.simple_risk(plan, self.paths)[1], feed.BUDGET)
        self.assertFalse(stage.safe(1))
        self.assertTrue(stage.safe(2))
        bad_legs = [{"status": "STOP", "order": None}, good]
        rows = [
            {"ready": False},
            {
                "ready": True,
                "paths": self.paths,
                "books": {
                    "H": b,
                    "M": {"route": {"status": "STOP", "legs": bad_legs}},
                    "B": {"route": {"status": "UNKNOWN", "legs": [good, {"order": None}]}},
                },
            },
        ]
        snapshot = copy.deepcopy(rows)
        result = execute(iter(rows))
        self.assertEqual(rows, snapshot)
        self.assertEqual(result["H"], {
            "active": 1, "base": 0, "route": 1, "stop": 0, "unknown": 0, "completed": 1,
            "tickets": 4, "staged": 1, "refused": 0, "cancelled": 4, "blocked_after_cancel": 4,
        })
        for key in ("M", "B"):
            self.assertEqual(result[key]["refused"], 1)
            self.assertEqual(result[key]["tickets"], 0)

    def test_empty_queues_without_receipt(self):
        plan = account.Plan((Q(0),), Q(0), (Q(0),), (Q(0),), Q(1), Q(0), ((), ()))
        done = account.confirm_sales(plan, account.initial(plan), Q(0))
        self.assertEqual((done.cash, done.due, done.next_action), (1, 0, "COMPLETE"))
        with self.assertRaises(ValueError):
            account.credit(plan, done, Q(0))
