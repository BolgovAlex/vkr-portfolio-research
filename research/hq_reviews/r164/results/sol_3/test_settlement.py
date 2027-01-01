"""Авторские проверки на вымышленных суммах и состояниях SPLIT"""

from dataclasses import asdict
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r164 import feed
from api import CashState, Stop, evaluate, second, settlement, start


def example():
    return dict(first=.20020, L=.31968, D=.10010, P=.30, S=.32, stock=.77980, A=.9992799)


class SettlementTests(unittest.TestCase):
    def test_partial_payment_stops_with_and_without_money_shortage(self):
        plan = example()
        state = start(.20020, plan, 10)
        before = second(state, 0, 10)
        half = second(state, plan["L"] / 2, 10)
        self.assertEqual((before.status, before.shortage), ("STOP_RECEIPT", True))
        self.assertEqual((half.status, half.shortage), ("STOP_RECEIPT", False))
        self.assertAlmostEqual(half.state.cash, .15984)
        self.assertAlmostEqual(half.state.outstanding, .15984)
        self.assertIsNone(half.state.second_debit)
        self.assertAlmostEqual(half.state.cash + half.state.outstanding, plan["L"])
        self.assertEqual(half.state.after_first, state.after_first)

    def test_resume_from_saved_partial_receipt_and_apply_once(self):
        plan = example()
        state = start(.20020, plan, 10)
        half = second(state, plan["L"] / 2, 10)
        copied = CashState(**json.loads(json.dumps(asdict(half.state))))
        retry = second(copied, plan["L"] / 2, 10)
        self.assertEqual(retry, half)
        finished = second(copied, plan["L"], 10)
        self.assertEqual(finished.status, "COMPLETE")
        self.assertAlmostEqual(finished.state.second_debit, .1002001)
        self.assertAlmostEqual(finished.state.cash, .2194799)
        self.assertAlmostEqual(finished.state.cash + plan["stock"], plan["A"])
        self.assertEqual(finished.state.outstanding, 0)
        self.assertEqual(second(finished.state, plan["L"], 10), finished)
        at_mark = second(copied, plan["L"], 0)
        self.assertAlmostEqual(at_mark.state.cash, .21958)
        self.assertAlmostEqual(at_mark.state.cash - finished.state.cash, .0001001)
        with self.assertRaises(Stop):
            second(copied, 0, 10)
        with self.assertRaises(Stop):
            second(copied, plan["L"] * 1.5, 10)

    def test_price_stop_retains_posted_receipt_and_first_stage(self):
        plan = example()
        state = start(.20020, plan, 10)
        stop = second(state, plan["L"], 11)
        self.assertEqual((stop.status, stop.shortage), ("STOP_PRICE", False))
        self.assertEqual(stop.state.after_first, state.after_first)
        self.assertIsNone(stop.state.second_debit)
        self.assertAlmostEqual(stop.state.cash, plan["L"])
        self.assertEqual(stop.state.outstanding, 0)

    def test_exact_cash_limit_and_full_receipt_rule(self):
        exact = start(0, {"first": 0, "L": .25, "D": .25}, 0)
        result = second(exact, .25, 0)
        self.assertEqual(result.status, "COMPLETE")
        self.assertEqual(result.state.cash, 0)
        incomplete = second(exact, .25 - feed.EPS / 2, 0)
        self.assertEqual((incomplete.status, incomplete.shortage), ("STOP_RECEIPT", False))
        short = start(0, {"first": 0, "L": .25, "D": .26}, 0)
        self.assertEqual(second(short, .25, 0).status, "STOP_CASH")
        with self.assertRaises(Stop):
            start(.1, {"first": .2, "L": .4, "D": 0.0}, 0)

    def test_counts_only_the_locked_split_plans(self):
        split, _ = feed.decision(dict(c=(0.0,) * 7, e=.85, fee=0.0, x=(.09,) * 7))
        exit_only, _ = feed.decision(dict(c=(), e=.63, fee=0.0, x=()))
        split["net"] = object()
        rows = (dict(books=dict.fromkeys(feed.BOOKS, split)),
                dict(books=dict.fromkeys(feed.BOOKS, exit_only)))
        counts, stops = evaluate(rows)
        self.assertEqual(set(counts), set(feed.BOOKS))
        self.assertEqual(set(counts["H"]), set(map(str, feed.BPS)))
        self.assertEqual(counts["H"]["10"], dict(delayed=1, both=1, pending=1,
                                                no_cash=1, half_cash=1, full_cash=0))
        self.assertEqual(stops["H"]["10"], dict(no_receipt=1, half_receipt=1,
                                              no_rule_only=0, half_rule_only=0))
        self.assertEqual(settlement(rows), counts)
