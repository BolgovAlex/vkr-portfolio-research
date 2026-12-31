from fractions import Fraction as Q
from itertools import product
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r150 import feed
from r150.results.sol_4 import api, run


ZERO = Q(0)


def package(m, n, z, *, e=ZERO, due=ZERO, remaining=ZERO, status="FULL"):
    return dict(
        m=m, z=z, e=e, due=due, remaining=remaining, ready=True,
        plans={arm: dict(n=n, status=status) for arm in feed.ARMS},
    )


def oracle(row, n, bp):
    """Перебор углов исполнения в вымышленном пакете с отдельной кассой"""
    share = Q(bp) / 10000
    f = Q(1, 1000)
    m, z, e = (row[k] for k in ("m", "z", "e"))
    prior_cash = 1 - e - sum(q * price for q, price in zip(m, z, strict=True))
    options = [
        (a, b) if a < b else (b, b + 1) if b < a else (a,)
        for a, b in zip(m, n, strict=True)
    ]
    for actual in product(*options):
        buys = sum(max(b - a, 0) * p for a, b, p in zip(m, actual, z, strict=True))
        sales = sum(max(a - b, 0) * p for a, b, p in zip(m, actual, z, strict=True))
        free = prior_cash - (1 + f) * (1 + share) * buys
        settled = free + (1 - f) * (e + (1 - share) * sales)
        exposure = [p * q for p, q in zip(z, actual, strict=True)]
        stock = sum(exposure)
        largest = max(exposure, default=ZERO)
        survivors = Q(3, 4) * (stock - largest)
        net = settled + stock
        yield (
            free,
            settled + survivors - row["due"],
            settled + (1 - f) * survivors - row["remaining"],
            net / 10 - largest,
            Q(4, 5) * net - stock,
        )


class PriceBuffer(unittest.TestCase):
    def test_exact_cap_then_one_unit_short(self):
        p = Q(2, 100)
        e = 1 - (1 + Q(1, 1000)) * (1 + Q(1, 100)) * p
        row = package((0,), (2,), (Q(1, 100),), e=e, due=Q(3, 4), remaining=Q(3, 4))
        self.assertEqual(api.buffer(row, "J"), dict(status="CAPPED", bp=Q(100)))
        self.assertEqual(min(map(min, oracle(row, (2,), 100))), 0)

        tick = Q(1, 10**12)
        beyond = dict(row, e=e + tick)
        edge = Q(100) - 10000 * tick / ((1 + Q(1, 1000)) * p)
        self.assertEqual(api.buffer(beyond, "J"), dict(status="BOUND", bp=edge))
        self.assertEqual(min(map(min, oracle(beyond, (2,), edge))), 0)
        self.assertLess(min(map(min, oracle(beyond, (2,), 100))), 0)

    def test_zero_boundary_and_stop(self):
        row = package((0,), (1,), (Q(1, 25),), e=1 - Q(1001, 1000) * Q(1, 25))
        self.assertEqual(api.buffer(row, "K"), dict(status="BOUND", bp=ZERO))
        row["e"] += Q(1, 10**12)
        self.assertEqual(api.buffer(row, "K"), dict(status="STOP", bp=None))

    def test_both_deadlines_use_fixed_future_commission(self):
        n = (4, 2, 3)
        row = package((6, 4, 0), n, (Q(1, 100), Q(1, 80), Q(1, 60)), e=Q(1, 10))
        worst = tuple(map(min, zip(*oracle(row, n, 10), strict=True)))
        row.update(due=worst[1], remaining=worst[2])
        self.assertEqual(api.buffer(row, "J"), dict(status="BOUND", bp=Q(10)))
        lines, sales = api._constraints(row, "J")
        self.assertTrue(sales)
        for bp in (0, 1, Q(999, 100), 10, Q(1001, 100), 100):
            direct = tuple(map(min, zip(*oracle(row, n, bp), strict=True)))
            affine = {
                name: min(line.margin - Q(bp) * line.erosion / 10000
                          for line in lines if line.name == name)
                for name in feed.CHECKS
            }
            self.assertEqual(tuple(affine.values()), direct)
        self.assertEqual(api._failed(lines, Q(1001, 100)), ("due", "remaining"))

    def test_one_share_differs_from_one_percent_of_the_order(self):
        # Продажа двух акций по 1 500 USD с входящего счета 100 000 USD
        row = package((8,), (6,), (Q(15, 1000),), due=Q(3, 4), remaining=Q(3, 4))
        self.assertEqual(api.buffer(row, "J"), dict(status="STOP", bp=None))
        self.assertEqual(api._failed(api._constraints(row, "J")[0], 0), ("issuer",))

        ratio = Q(1, 100)
        unfilled = 2 * ratio
        marked = (6 + unfilled) * row["z"][0]
        sold = (2 - unfilled) * row["z"][0]
        net = 1 - (1 - (1 - feed.F) * (1 - ratio)) * sold
        self.assertGreaterEqual(net / 10, marked)
        self.assertGreaterEqual(net - marked, row["due"])
        self.assertGreaterEqual(net - marked, row["remaining"])

    def test_confirmed_exit_price_and_fee_do_not_move(self):
        row = package((), (), (), e=Q(1, 2), due=Q(1999, 2000), remaining=Q(1999, 2000))
        self.assertEqual(api.buffer(row, "K"), dict(status="CAPPED", bp=Q(100)))
        self.assertEqual(min(map(min, oracle(row, (), 100))), 0)

    def test_override_and_unknown(self):
        row = package((0, 0), (1, 0), (Q(1, 20), None), e=Q(97, 100), status="PARTIAL")
        self.assertEqual(api.buffer(row, "J"), dict(status="STOP", bp=None))
        self.assertEqual(api.buffer(row, "J", (0, 0)), dict(status="CAPPED", bp=Q(100)))
        with self.assertRaises(ValueError):
            api.buffer(row, "J", (0, 1))
        for status in ("INACTIVE", "UNKNOWN", "STOP"):
            row["plans"]["J"]["status"] = status
            self.assertIsNone(api.buffer(row, "J", (0, 0)))

    def test_pair_requires_full_coverage_and_current_sale(self):
        row = package((2,), (1,), (Q(1, 25),))
        book = run._empty(feed)
        run._accumulate(book, row, {arm: run._trial(api, row, arm) for arm in feed.ARMS})
        self.assertEqual(book["pairs"]["full_with_sales"]["grid"]["100"]["both"], 1)
        row["plans"]["J"]["status"] = "PARTIAL"
        run._accumulate(book, row, {arm: run._trial(api, row, arm) for arm in feed.ARMS})
        self.assertEqual(book["pairs"]["full_with_sales"]["evaluated"], 1)
        self.assertEqual(book["arms"]["PARTIAL"]["J"]["evaluated"], 1)


if __name__ == "__main__":
    unittest.main()
