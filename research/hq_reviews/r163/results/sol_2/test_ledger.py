from dataclasses import asdict
import json
import unittest
from unittest.mock import patch

from api import CALENDAR, USD_EPS, feed, follow, ledger, pay, settle, start
from demo import checkpoint, resume
from run import calculate, section


def synthetic_panel():
    rows = []
    for i, (day, end) in enumerate(CALENDAR):
        books = {}
        for book in feed.BOOKS:
            if i == 0:
                cash, growth, buy, sale = 1.0, 2.0, 0.8, 0.0
            elif i == 1:
                cash, growth, buy, sale = 0.1, 1.0, 0.5, 0.6
            else:
                cash, growth, buy, sale = 0.2, 1.0, 0.0, 0.0
            points = {(f, price): dict(A=1.0, z=0.0, payment=buy, proceeds=sale)
                      for f in feed.FEES for price in feed.SYM}
            if i == 1 and book == "H":
                for f in feed.FEES:
                    points[f, feed.HOT] = dict(A=0.99, z=-0.01,
                                                payment=0.65, proceeds=0.748)
            books[book] = dict(cash=cash, G=growth, weight=0.8, points=points)
        rows.append(dict(day=day, end=end, books=books))
    return rows


class TestLedger(unittest.TestCase):
    def test_return_and_resume_at_boundary(self):
        state, steps = checkpoint()
        second = steps[-1]
        self.assertEqual(second["bridge_used"], 40000)
        self.assertEqual(second["claim_before_settlement"], 60000)
        self.assertEqual(second["available_after_purchase"], 10000)
        self.assertEqual(second["nav_with_claim"], 150000)
        self.assertEqual(second["bridge_returned"], 40000)
        self.assertEqual(second["book_cash_next"], 20000)
        self.assertEqual(second["outside_next"], 50000)
        self.assertEqual(second["nav_at_close"], 175000)

        resumed = resume(json.loads(json.dumps(asdict(state))))
        self.assertEqual(resumed["at_boundary"]["bridge_returned"], 50000)
        self.assertEqual(resumed["at_boundary"]["available_after_purchase"], 0)
        self.assertEqual(resumed["above_boundary"]["bridge_needed"], 51250)
        self.assertEqual(resumed["above_boundary"]["status"], "STOP")
        self.assertEqual(resumed["above_boundary"]["purchases"], 0)

    def test_full_exit_preserves_net_sales_and_expense(self):
        s = start(50)
        _, position = pay(s, 1.0, 0.8, dict(A=1.0, payment=0.8, proceeds=0.0), 0)
        state = settle(position, 2.0)
        _, exiting = pay(state, 0.1, 0.0, dict(A=0.99, payment=0, proceeds=0.89), 0)
        self.assertAlmostEqual(exiting.claim, 89000)
        closed = settle(exiting, 1.0)
        self.assertAlmostEqual(closed.nav, 149000)
        self.assertEqual(closed.stock, 0)
        self.assertEqual(closed.outside, 50000)

    def test_refusal_precedes_outcome_and_stops_iteration(self):
        class Locked(dict):
            def __getitem__(self, key):
                if key == "G":
                    raise AssertionError("Исход в неоплаченном переходе")
                return super().__getitem__(key)

        rows = synthetic_panel()
        rows[1]["books"]["H"] = Locked(rows[1]["books"]["H"])

        def steps():
            yield from feed.steps(rows[:2], "H", 10)
            raise AssertionError("Счет дошел до следующего сигнала")

        self.assertIsNone(follow(steps(), 10, 0, 100))

    def test_grid_changes_when_shared_calendar_raises_payment(self):
        rows = synthetic_panel()
        result = ledger(rows)
        self.assertEqual(set(result), {"10", "3"})
        for books in result.values():
            self.assertEqual(set(books), set("HBME"))
            self.assertEqual(books["H"]["0"]["base"], [True, True, True, False, False])
            self.assertEqual(books["H"]["0"]["low"], [True, True, False, False, False])
            self.assertEqual(books["H"]["100"]["low"], [True] * 5)
            self.assertEqual(books["M"]["0"]["base"], books["M"]["0"]["low"])
        with self.assertRaises(ValueError):
            ledger(rows[:-1])
        with patch("run.feed.panel", return_value=rows[:-1]):
            stopped = calculate("TEST")
        self.assertIsNone(stopped["result"])
        self.assertIn("UNKNOWN", section(stopped))

    def test_funding_dollar_tolerance(self):
        state, _ = checkpoint()
        for delta, allowed in ((0.0, True), (0.25 * USD_EPS, True), (3 * USD_EPS, False)):
            q = (70000 + delta) / state.invested
            _, pending = pay(state, 0.16, 0.8, dict(A=1, payment=q, proceeds=q + 0.04), 0)
            self.assertEqual(pending is not None, allowed)
            if allowed:
                self.assertAlmostEqual(settle(pending, 1).outside, 50000)


if __name__ == "__main__":
    unittest.main()
