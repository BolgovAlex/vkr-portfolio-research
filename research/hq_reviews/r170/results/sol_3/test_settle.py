"""Точные проводки R170 на вымышленных состояниях"""

import unittest
from fractions import Fraction as Q

from run import feed
from api import finish, receive, settle, stages


def scenario(c, e, z, changes=None, chosen=None):
    book = feed.frame(c, e, z)
    paths = dict.fromkeys(feed.LAWS, (changes if changes is not None else (Q(0),) * len(z),))
    plan = feed.partial(book, book["d"])
    book.update(
        status="PROP" if chosen is None else "ALLOC",
        chosen=book["prop"] if chosen is None else chosen,
        target_risk=feed.risk(paths, z) + plan["fee"],
    )
    return book, paths


def hedge():
    return scenario(
        (Q(".08"), 0, 0), Q(".899994"), (Q(".08"),) * 3,
        (Q("-.75"), Q(".6"), 0), (0, Q(".02"), 0),
    )


def row(book, paths=None):
    return dict(ready=True, books=dict.fromkeys(feed.BOOKS, book), paths=paths)


class SettlementTests(unittest.TestCase):
    def test_exact_balance_on_rescued_package(self):
        book, paths = hedge()
        prop = feed.partial(book, book["prop"])
        self.assertGreater(feed.risk(paths, prop["y"]) + prop["fee"], feed.BUDGET)
        sold, first, final = stages(book, paths)
        self.assertEqual(sold.cash, Q(".020006"))
        self.assertEqual(sold.due, Q(".8997240018"))
        self.assertEqual(sold.fee, Q(".0002699982"))
        self.assertEqual(first.cash, 0)
        self.assertEqual(first.required_receipt, Q(".140042"))
        self.assertEqual(first.positions, (Q(".08"), Q(".02"), 0))
        self.assertEqual(final.positions, book["z"])
        self.assertEqual(final.due, 0)
        self.assertEqual(final.cash, Q(".7596820018"))
        self.assertEqual(final.fee, Q(".0003179982"))

    def test_receipt_replay_and_second_purchase_once(self):
        _, first, baseline = stages(*hedge())
        part = receive(first, "part", first.required_receipt)
        self.assertEqual(part.cash, first.debit)
        self.assertEqual(part.nav, first.nav)
        self.assertEqual(finish(part), (part, "WAIT_RECEIPT"))
        self.assertEqual(receive(part, "part", first.required_receipt), part)
        with self.assertRaisesRegex(ValueError, "STOP_RECEIPT"):
            receive(part, "part", first.required_receipt / 2)
        with self.assertRaisesRegex(ValueError, "STOP_RECEIPT"):
            receive(part, "rest", part.due + Q(".000001"))
        credited = receive(part, "rest", part.due)
        final, status = finish(credited)
        self.assertEqual(status, "COMPLETE")
        self.assertEqual((final.cash, final.positions, final.fee),
                         (baseline.cash, baseline.positions, baseline.fee))
        self.assertEqual(finish(final), (final, "COMPLETE"))
        self.assertEqual(receive(final, "rest", part.due), final)

    def test_no_buyback_even_when_amount_matches(self):
        book, paths = scenario((Q(".08"), 0), Q(".90"), (0, Q(".08")))
        book["chosen"] = (book["U"], 0)
        with self.assertRaisesRegex(ValueError, "STOP_DIRECTION"):
            stages(book, paths)

    def test_round_trip_fee_can_break_a_binding_risk_budget(self):
        book, _ = scenario((Q(".04"),), Q(".01"), (Q(".08"),))
        target_fee = feed.F * (book["S"] + book["P"])
        change = -(feed.BUDGET - target_fee) / Q(".08")
        book, paths = scenario((Q(".04"),), Q(".01"), (Q(".08"),), (change,))
        _, _, final = stages(book, paths)
        target_risk = feed.risk(paths, final.positions) + final.fee
        self.assertEqual(target_risk, feed.BUDGET)
        self.assertGreater(target_risk + 2 * feed.F * Q(".01"), feed.BUDGET)

    def test_credit_grid_and_status_counts(self):
        near_full = scenario((0,) * 8, Q(".97"), (Q(".09875"),) * 8)
        cases = [
            hedge(), near_full, scenario((0,), 1, (Q(".08"),)),
            scenario((0,), 0, (Q(".08"),)), scenario((Q(".1"),), 0, (0,)),
        ]
        rows = [row(*item) for item in cases]
        rows.extend((row(dict(status="STOP")), row(dict(status="UNKNOWN")), dict(ready=False)))
        expected = dict(
            active=7, prop=4, alloc=1, stop=1, unknown=1, staged=2,
            no_buy=1, full_now=1, wait_all=1,
            credit={"0": 0, "25": 2, "50": 2, "75": 2, "100": 3},
            requires_all=0,
        )
        self.assertEqual(settle(iter(rows)), dict.fromkeys(feed.BOOKS, expected))
        _, first, _ = stages(*near_full)
        self.assertLess(Q(3, 4) * first.due, first.required_receipt)
        self.assertLess(first.required_receipt, first.due)


if __name__ == "__main__":
    unittest.main()
