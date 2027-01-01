from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r167 import feed
from api import _summarize, external


def book(nav, old, target, exits=0):
    return feed.book(nav, (Q(v, nav) for v in old), (Q(v, nav) for v in target), Q(exits, nav))


def row(a, b):
    empty = book(1000, (0,) * len(a["old"]), (0,) * len(a["old"]))
    books = {"H": a, "B": b, "M": empty}
    return {
        "books": books,
        "pairs": {name: feed.merge(*(books[k] for k in name)) for name in feed.PAIRS},
    }


class ExternalTest(unittest.TestCase):
    def test_orders_same_full_and_partial(self):
        a = book(1000, (0, 30, 50, 5, 0), (20, 0, 20, 5, 10), 80)
        b = book(2000, (0, 0, 0, 5, 0), (10, 30, 10, 5, 0), 20)
        case = row(a, b)
        summary = external(iter([case]))["HB"]
        self.assertEqual(
            [summary[k] for k in ("orders_before", "orders_same", "orders_after", "full", "partial")],
            [7, 6, 3, 1, 1],
        )
        self.assertEqual(summary["crossed"], 1)
        self.assertEqual(case["pairs"]["HB"]["X"], 20)

    def test_exit_without_key_does_not_close_a_buy(self):
        case = row(book(1000, (0,), (0,), 90), book(1000, (0,), (90,)))
        result, notes = _summarize([case])
        hb = result["HB"]
        self.assertEqual([hb[k] for k in ("orders_before", "orders_same", "orders_after")], [1, 1, 1])
        self.assertEqual([hb[k] for k in ("crossed", "full", "partial")], [0, 0, 0])
        self.assertEqual(notes["months_with_unkeyed_exit"], {"H": 1, "B": 0, "M": 0})

    def test_exact_order_and_month_threshold_use_different_criteria(self):
        tiny = 2 * feed.EPS
        case = row(book(1000, (tiny,), (0,)), book(1000, (0,), (tiny,)))
        hb = external([case])["HB"]
        self.assertEqual(case["pairs"]["HB"]["X"], feed.EPS)
        self.assertEqual([hb[k] for k in ("crossed", "full", "partial", "orders_after")], [0, 1, 0, 0])

    def test_zero_credit_current_netting_is_sufficient(self):
        case = row(book(1000, (0, 960), (90, 0)), book(1000, (40, 920), (0, 0)))
        result, notes = _summarize([case])
        self.assertEqual(result["HB"]["grid"]["0"], {"pool_ok": 0, "net_ok": 1})
        self.assertEqual(notes["hb_zero"], {"separate_ok": 0, "lock_ok": 1})
        self.assertEqual(result["HB"]["grid"]["100"], {"pool_ok": 1, "net_ok": 1})


if __name__ == "__main__":
    unittest.main()
