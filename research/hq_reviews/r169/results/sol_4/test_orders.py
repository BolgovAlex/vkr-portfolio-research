from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r169 import feed
from api import _summarize, orders


def book(x, c, e, h, b):
    risk, _ = feed.risks(h, b)
    data = {"x": tuple(map(Q, x)), "c": tuple(map(Q, c)), "e": Q(e), "risk": risk}
    return dict(data, k=feed.choose(data))


def row(data):
    return {"ready": True, "books": dict.fromkeys(feed.BOOKS, data)}


class OrdersTest(unittest.TestCase):
    def setUp(self):
        self.h = (Q("0.048"),) * 40
        self.b = (Q("0.09"),) + (0,) * 39

    def test_lower_target_can_reverse_a_buy_and_increase_cost(self):
        data = book(("0.08", "0.04"), ("0.075", "0.07"), "0.01", self.h, self.b)
        rows = [row(data), {"ready": False, "books": {}}]
        result, mix = _summarize(rows)
        self.assertEqual(orders(iter(rows)), result)
        self.assertEqual(result["H"], {
            "active": 1, "gap": 1, "cut": 1, "mix_cut": 1, "changed": 1,
            "turns": 1, "more_turnover": 1, "less_turnover": 0, "mix_endpoint_fail": 0,
        })
        self.assertEqual(mix["H"], {"changed": 1, "turns": 0, "more_turnover": 1, "less_turnover": 0})

    def test_exit_is_counted_once_and_zero_is_not_a_turn(self):
        data = book(("0.08", "0.04"), ("0.08", "0.07"), "0.01", self.h, self.b)
        max_plan = feed.trade(data, data["k"]["MAX"])
        self.assertEqual(max_plan["d"][0], 0)
        self.assertEqual(max_plan["sales"], Q("0.04"))
        h = orders([row(data)])["H"]
        self.assertEqual([h[k] for k in ("changed", "turns", "more_turnover")], [1, 0, 1])

    def test_endpoint_budget_at_equality_and_just_above(self):
        e = Q("0.02")
        boundary = feed.BUDGET - feed.F * e
        books = [
            book(("0.08",), ("0.08",), e, (risk,) + (0,) * 19, (0,) * 20)
            for risk in (boundary, boundary + Q(1, 10**12))
        ]
        for data in books:
            self.assertEqual(data["k"]["MIX"], feed.GRID)
        h = orders(map(row, books))["H"]
        self.assertEqual([h[k] for k in ("active", "mix_cut", "mix_endpoint_fail")], [2, 1, 1])
        self.assertEqual(h["cut"], 0)

    def test_changed_orders_can_leave_turnover_equal(self):
        data = book(("0.05", "0.05"), ("0.01", "0.07"), "0.01", self.h, self.b)
        h = orders([row(data)])["H"]
        self.assertEqual([h[k] for k in ("changed", "turns", "more_turnover", "less_turnover")], [1, 0, 0, 0])


if __name__ == "__main__":
    unittest.main()
