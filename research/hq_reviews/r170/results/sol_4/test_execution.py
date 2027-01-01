from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r170 import feed
from api import _omit_largest, _second_short, _summarize, execution


def scenario(book, returns, proposal=None):
    paths = dict.fromkeys(feed.LAWS, (tuple(map(Q, returns)),))
    feed.decide(book, paths, lambda *_: proposal)
    return {"ready": True, "paths": paths, "books": dict.fromkeys(feed.BOOKS, book)}


class ExecutionTest(unittest.TestCase):
    def test_equal_largest_purchases_use_first_index_and_charge_fee(self):
        old = 1 - Q("0.1") * (1 + feed.F)
        book = feed.frame((0, 0, old), 0, (Q("0.08"), Q("0.08"), 0))
        row = scenario(book, ("0.5", "-1", "0"))
        self.assertEqual(book["chosen"], (Q("0.05"), Q("0.05"), 0))
        reduced = _omit_largest(book["chosen"])
        self.assertEqual(reduced, (0, Q("0.05"), 0))
        step = feed.partial(book, reduced)
        self.assertEqual(feed.risk(row["paths"], step["y"]), feed.BUDGET)
        self.assertEqual(step["fee"], feed.F * (old + Q("0.05")))
        result, details = _summarize([row])
        self.assertEqual(execution([row]), result)
        self.assertEqual(result["H"], {
            "active": 1, "prop": 1, "alloc": 0, "stop": 0, "unknown": 0, "staged": 1,
            "omitted": 1, "breaches": 1, "endpoint_safe": 1, "short": {"1": 0, "10": 0, "100": 0},
        })
        self.assertEqual(details["H"]["proportional_breaches"], 0)
        self.assertEqual(details["H"]["omission_only"], 1)

    def test_omission_uses_accepted_allocation(self):
        cash = Q("0.036") * (1 + feed.F)
        book = feed.frame((0, Q("0.07"), 1 - cash - Q("0.07")), 0, (Q("0.06"), Q("0.09"), 0))
        proposal = {"p": (Q("0.036"), 0, 0), "theta": (1, 0), "w": ((1,), (0,))}
        row = scenario(book, ("0.8", "-1", "0"), proposal)
        self.assertEqual(book["status"], "ALLOC")
        result, details = _summarize([row])
        self.assertEqual([result["H"][k] for k in ("alloc", "breaches", "endpoint_safe")], [1, 1, 0])
        self.assertEqual(details["H"]["proportional_breaches"], 1)

    def test_without_first_payment_and_without_purchase_are_separate(self):
        delayed = scenario(feed.frame((1, 0), 0, (0, Q("0.08"))), (0, 0))
        empty = scenario(feed.frame((1,), 0, (0,)), (0,))
        early = scenario(feed.frame((0,), 0, (Q("0.08"),)), (0,))
        result, details = _summarize([delayed, empty, early, {"ready": False}])
        self.assertEqual([result["H"][k] for k in ("active", "omitted", "staged")], [3, 1, 0])
        self.assertEqual(result["H"]["short"], {"1": 0, "10": 0, "100": 0})
        self.assertEqual([details["H"][k] for k in ("second_only", "no_purchase", "full_first")], [1, 1, 1])

    def test_second_payment_exact_touch_and_fee_on_worse_price(self):
        remaining = Q("0.2")
        factor = 1 + Q(10, 10000)
        due = (1 + feed.F) * factor * remaining
        self.assertFalse(_second_short(due, remaining, 10))
        self.assertTrue(_second_short(due - Q(1, 10**12), remaining, 10))
        original_fee = factor * remaining + feed.F * remaining
        self.assertTrue(_second_short(original_fee, remaining, 10))
        self.assertTrue(_second_short(due, remaining, 100))

    def test_stop_and_unknown_do_not_create_execution_trials(self):
        row = {
            "ready": True,
            "paths": {},
            "books": {"H": {"status": "STOP"}, "M": {"status": "UNKNOWN"}, "B": {"status": "STOP"}},
        }
        result = execution([row])
        self.assertEqual([result["H"][k] for k in ("active", "stop", "omitted")], [1, 1, 0])
        self.assertEqual([result["M"][k] for k in ("active", "unknown", "omitted")], [1, 1, 0])


if __name__ == "__main__":
    unittest.main()
