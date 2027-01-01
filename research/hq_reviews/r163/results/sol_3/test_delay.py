"""Авторские проверки на малых вымышленных путях"""

from itertools import product
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r163 import feed
from api import Stop, delay, requirements
from run import summarize


def path(layout):
    v = 1.0
    rows = []
    for cash, cash_next, growth, choices in layout:
        points = {
            (fee, price): dict(A=a, payment=q, proceeds=a * growth * cash_next - cash + q)
            for fee in feed.FEES
            for price, (a, q) in zip(feed.SYM, choices, strict=True)
        }
        rows.append(dict(cash=cash, G=growth, points=points,
                         base={fee: v for fee in feed.FEES}))
        v *= choices[0][0] * growth
    return rows


def illustration():
    return path((
        (.25, .375, 1, ((1, .375), (1, .375))),
        (.375, .375, 1, ((1, .25), (1, .25))),
    ))


def chronological(rows, prices, fee, rho):
    """Независимая сверка потребности при условной оплате всего выбранного пути"""
    value = 1.0
    previous_sales = 0.0
    ordinary = late = opening = 0.0
    for e, price in zip(rows, prices, strict=True):
        point = e["points"][fee, price]
        need = value * (point["payment"] - e["cash"] - rho / 100 * point["proceeds"])
        ordinary = max(ordinary, need)
        late = max(late, previous_sales + need)
        opening = max(opening, previous_sales - value * e["cash"])
        previous_sales = (1 - rho / 100) * point["proceeds"] * value
        value *= point["A"] * e["G"]
    return ordinary, late, opening


class DelayTests(unittest.TestCase):
    def test_signed_current_need_and_first_package(self):
        rows = illustration()
        first = requirements(rows[:1], 10, 0)
        self.assertEqual((first.ordinary, first.late), (.125, .125))
        limits = requirements(rows, 10, 0)
        self.assertEqual(limits.ordinary, .125)
        self.assertEqual(limits.late, .375)
        self.assertEqual(limits.pretrade, .125)
        self.assertTrue(feed.funded(limits.ordinary, 75))
        self.assertFalse(feed.funded(limits.late, 75))
        self.assertTrue(feed.funded(limits.late, 50))

    def test_two_prices_matches_all_short_calendars(self):
        rows = path((
            (.25, .375, 1.05, ((1.0, .37), (.98, .39))),
            (.375, .34, .90, ((1.0, .25), (.96, .26))),
            (.34, .30, 1.20, ((1.0, .50), (.97, .48))),
        ))
        for k in range(4):
            calendars = [p for p in product(feed.SYM, repeat=len(rows)) if p.count(feed.HOT) <= k]
            for rho in feed.GRID:
                exact = tuple(map(max, zip(*(chronological(rows, p, 10, rho) for p in calendars))))
                calculated = requirements(rows, 10, rho, budget=k)
                for estimate, reference in zip(calculated, exact, strict=True):
                    self.assertAlmostEqual(estimate, reference, places=12)

    def test_wait_after_last_payment_keeps_total_capital(self):
        rows = illustration()
        cash, pending, v = 62_500, 0, 50_000
        for e in rows:
            point = e["points"][10, feed.BASE]
            self.assertGreaterEqual(cash, v * point["payment"])
            cash -= v * point["payment"]
            cash += pending
            pending = v * point["proceeds"]
        stocks = 31_250
        self.assertEqual((cash, pending), (56_250, 12_500))
        self.assertEqual(cash + pending + stocks, 100_000)
        cash += pending
        self.assertEqual((cash, cash + stocks), (68_750, 100_000))

    def test_grid_for_independent_owners_and_minimum_access(self):
        chain = tuple(dict(books={book: e for book in feed.BOOKS}) for e in illustration())
        result = delay(chain)
        for books in result.values():
            for levels in books.values():
                self.assertEqual(levels["0"]["sym"], [True, True, True, True, False])
                self.assertEqual(levels["0"]["late"], [True, True, True, False, False])
                self.assertEqual(levels["100"]["late"], [True] * 5)
        report = summarize(result)
        self.assertEqual(report["lost"]["10"]["0"], 4)
        self.assertEqual(report["minimum_rho"]["10"]["HM"]["sym"][3], 0)
        self.assertEqual(report["minimum_rho"]["10"]["HM"]["late"][3], 25)

    def test_exact_funding_boundary_and_invalid_cash_carry(self):
        rows = path((
            (.25, .5, 1, ((1, .5), (1, .5))),
            (.5, .5, 1, ((1, .75), (1, .75))),
        ))
        limits = requirements(rows, 10, 0)
        self.assertEqual(limits.late, 1)
        self.assertTrue(feed.funded(limits.late, 50))
        self.assertFalse(feed.funded(limits.late + 3 * feed.EPS, 50))
        rows[1] = dict(rows[1], cash=.4)
        with self.assertRaisesRegex(Stop, "перенос кассы"):
            requirements(rows, 10, 0)
