"""Защита границы и порядка префиксов на вымышленных состояниях"""

import unittest
from fractions import Fraction as Q

from run import feed
from api import funds, prefix_funds, second_funds


def book_with_route(z, exit_share, order, status):
    book = feed.previous.frame((Q(0),) * len(z), exit_share, z)
    book.update(status="PROP", chosen=book["prop"])
    book["route"] = dict(status=status, legs=(dict(), dict(order=order)))
    return book


def alternative():
    z = tuple(map(Q, (".09", ".08", ".07", ".02", ".02", ".09", ".09", ".09")))
    return book_with_route(z, Q(".979994"), (4, 3, 2, 1, 7, 0, 5, 6), "ROUTE")


def row(book):
    return dict(ready=True, books=dict.fromkeys(feed.BOOKS, book))


class FundsTests(unittest.TestCase):
    def test_exact_touch_and_no_skipping(self):
        cost = 1 + feed.F
        stage = prefix_funds(Q(0), 16 * cost, (8, 4, 4))
        self.assertEqual(stage.required_receipts, (8 * cost, 12 * cost, 16 * cost))
        self.assertEqual(stage.funded_length(stage.due / 4), 0)
        self.assertEqual(stage.funded_length(stage.due / 2 - Q(1, 10**12)), 0)
        self.assertEqual(stage.funded_length(stage.due / 2), 1)
        self.assertEqual(stage.funded_length(stage.due * Q(3, 4)), 2)
        self.assertEqual(stage.funded_length(stage.due), 3)

    def test_empty_second_stage_and_zero_proceeds(self):
        empty = prefix_funds(Q(0), Q(0), ())
        self.assertEqual(empty.required_receipts, ())
        self.assertEqual(empty.funded_length(Q(0)), 0)
        cost = 1 + feed.F
        no_credit = prefix_funds(cost, Q(0), (1, 1))
        self.assertEqual(no_credit.required_receipts, (0, cost))
        self.assertEqual(no_credit.funded_length(Q(0)), 1)
        with self.assertRaisesRegex(ValueError, "STOP_CREDIT"):
            no_credit.funded_length(cost)

    def test_given_order_and_cash_before_credit(self):
        book = alternative()
        stage = second_funds(book)
        factor = (1 + feed.F) * Q(53, 55)
        expected = tuple(factor * Q(v) for v in (".02", ".04", ".11", ".19", ".28", ".37", ".46", ".55"))
        self.assertEqual(stage.required_receipts, expected)
        self.assertEqual(stage.due, (1 - feed.F) * Q(".979994"))
        self.assertEqual(stage.funded_length(Q(0)), 0)
        self.assertEqual(stage.funded_length(stage.due / 4), 4)

        same_book = dict(book, route=dict(status="BASE", legs=({}, dict(order=(0, 5, 6, 7, 1, 2, 3, 4)))))
        simple = second_funds(same_book)
        self.assertEqual(simple.required_receipts[-1], stage.required_receipts[-1])
        self.assertEqual(simple.funded_length(simple.due / 4), 2)

    def test_complete_route_counts_and_unknown_are_separate(self):
        empty = book_with_route((Q(".08"),), Q(0), (), "BASE")
        rows = [
            row(alternative()), row(empty), row(dict(route=dict(status="STOP"))),
            row(dict(route=dict(status="UNKNOWN"))), dict(ready=False),
        ]
        expected = dict(
            active=4, base=1, route=1, stop=1, unknown=1, staged=1,
            second_tickets=8, rises=7,
            started={"0": 0, "25": 1, "50": 1, "75": 1, "100": 1},
            finished={"0": 0, "25": 0, "50": 0, "75": 1, "100": 1},
            funded_tickets={"0": 0, "25": 4, "50": 7, "75": 8, "100": 8},
        )
        self.assertEqual(funds(iter(rows)), dict.fromkeys(feed.BOOKS, expected))

    def test_zero_first_payment_and_invalid_order(self):
        later = book_with_route((Q(".08"),), Q(1), (0,), "BASE")
        self.assertEqual(later["U"], 0)
        result = funds([row(later)])
        self.assertEqual((result["H"]["staged"], result["H"]["finished"]["25"]), (1, 1))

        invalid = alternative()
        invalid["route"]["legs"][1]["order"] = (4, 3, 2, 1, 7, 0, 5, 5)
        with self.assertRaisesRegex(ValueError, "STOP_ORDER"):
            funds([row(invalid)])


if __name__ == "__main__":
    unittest.main()
