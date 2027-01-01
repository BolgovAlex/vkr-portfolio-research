from copy import deepcopy
from fractions import Fraction as Q
from math import isqrt
import unittest
from unittest.mock import patch

from api import Close, HURDLE, evaluate, feed, ledger, payment, terminal_status
from app import EXAMPLE, quote
from run import calculate


def books_with_crossing():
    a = feed.book(1000, (0, Q(8, 100)), (Q(9, 100), Q(6, 100)), Q(88, 100))
    b = feed.book(1000, (Q(10, 100), 0), (0, Q(94, 1000)), Q(86, 100))
    return {"H": a, "B": b, "M": a}


def two_steps():
    rows = []
    books = books_with_crossing()
    previous = dict.fromkeys(feed.PAIRS, feed.ZERO)
    for start, end in (("TEST_0", "TEST_1"), ("TEST_1", "TEST_2")):
        pairs = {}
        for name in feed.PAIRS:
            a, b = name
            pair = feed.merge(books[a], books[b], feed.HALF, previous[name])
            pairs[name] = pair
            previous[name] += pair["saving"]
        closed = {k: b["nav"] - feed.F * (b["P"] + b["S"]) for k,b in books.items()}
        rows.append(dict(day=start, end=end, books=books, pairs=pairs, close=closed))
        books = {
            k: feed.book(closed[k], (x / closed[k] for x in b["target"]),
                         (x / closed[k] for x in b["target"]), 0)
            for k, b in books.items()
        }
    return rows


class TestLedger(unittest.TestCase):
    def test_exact_carry_and_crossing_result(self):
        rows = two_steps()
        result, lock = evaluate(rows)
        self.assertEqual(ledger(rows), result)
        self.assertEqual(set(result), {"HB", "HM", "BM"})
        hb = result["HB"]
        self.assertEqual((hb["n"], hb["crossed"]), (2,1))
        self.assertEqual(hb["grid"]["0"], {"pool_ok": 1, "net_ok": 2})
        self.assertEqual(hb["grid"]["100"], {"pool_ok": 2, "net_ok": 2})
        self.assertEqual(lock, 2)
        self.assertTrue(hb["rank_changed"])
        self.assertFalse(hb["benchmark"])
        broken = deepcopy(rows)
        broken[1]["pairs"]["HB"]["K"] += broken[0]["pairs"]["HB"]["saving"]

        class Locked(dict):
            def __getitem__(self, key):
                if key == "close":
                    raise AssertionError("Закрытие прочитано до сверки заявки")
                return super().__getitem__(key)

        broken[1] = Locked(broken[1])
        with self.assertRaises(ValueError):
            ledger(broken)

    def test_exact_benchmark_and_zero_rank(self):
        scale = 10**30
        root = isqrt(HURDLE.numerator * scale**2 // HURDLE.denominator)
        lo, hi = Q(root, scale), Q(root + 1, scale)
        self.assertLess(lo**2, HURDLE)
        self.assertGreaterEqual(hi**2, HURDLE)
        self.assertFalse(terminal_status(Close(0, lo, lo-1, Q(1), Q(1)))["benchmark"])
        self.assertTrue(terminal_status(Close(0, hi, hi-1, Q(1), Q(1)))["benchmark"])
        self.assertTrue(terminal_status(Close(0, Q(1), Q(1,10), Q(9,10), Q(1)))["rank_changed"])
        self.assertFalse(terminal_status(Close(0, Q(1), Q(0), Q(1), Q(1)))["rank_changed"])

    def test_savings_once_and_unpaid_has_no_orders(self):
        good = quote(EXAMPLE)
        self.assertEqual(good["status"], "PAID_IN_MODEL")
        self.assertEqual(good["mode_status"], dict(SEPARATE="STOP", POOL="STOP", LOCK="STOP", NET="READY"))
        self.assertEqual(good["orders"], [
            {"id":"TEST_X","side":"SELL","nominal_usd":"5"},
            {"id":"TEST_Y","side":"BUY","nominal_usd":"37"},
        ])
        self.assertEqual(good["receivable_usd"], "894.7315")
        self.assertEqual(good["exit_without_key_usd"], "890")
        self.assertEqual(good["cash_after_full_settlement_usd"], "895.7204")
        self.assertEqual(good["saving_posted_usd"], "0.033")
        self.assertEqual(good["saved_in_next_cash_usd"], "18.033")
        for saved in ("10", "17"):
            denied = quote(dict(EXAMPLE, saved_usd=saved))
            self.assertEqual(denied["status"], "STOP")
            self.assertNotIn("orders", denied)
            self.assertNotIn("cash_after_purchase_usd", denied)
            self.assertEqual(denied["saving_posted_usd"], "0")

    def test_cash_epsilon_touch(self):
        debit = (1 + feed.F) * 20
        self.assertTrue(payment(20,0,debit-feed.EPS,0).funded)
        self.assertFalse(payment(20,0,debit-2*feed.EPS,0).funded)

    def test_public_stop_and_close_request(self):
        with patch("run.feed.panel", return_value=[]) as ref:
            result, lock = calculate("TEST")
        self.assertTrue(ref.call_args.kwargs["with_close"])
        self.assertEqual(result["status"], "STOP")
        self.assertIsNone(result["result"])
        self.assertIsNone(lock)


if __name__ == "__main__":
    unittest.main()
