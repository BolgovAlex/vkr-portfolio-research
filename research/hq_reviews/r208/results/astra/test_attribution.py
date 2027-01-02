"""Проверка разложения на номинальном пути и при полном выходе из акций"""

from decimal import Decimal
from fractions import Fraction
from itertools import permutations
from math import prod
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r208 import feed
from r208.results.astra.api import attribution, study


def read_fraction(text):
    a, _, b = text.partition("/")
    return Fraction(int(Decimal(a)), int(Decimal(b or "1")))


def factors(c):
    # Независимый способ получить X из старой стоимости и сделок по отметкам
    nav = c["opening"]["nav"]
    x = c["opening"]["equity"] + sum(
        a["q"] * a["m"] for a in c["assets"].values() if a["q"]
    )
    return nav, Fraction(x, nav), Fraction(c["equity"] - x, x)


def by_order(left, right):
    target, initial = factors(left), factors(right)
    delta = [Fraction(0) for _ in initial]
    for order in permutations(range(3)):
        state = list(initial)
        for i in order:
            previous = prod(state)
            state[i] = target[i]
            delta[i] += Fraction(prod(state) - previous, 6)
    return delta


class Results(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = study()

    def test_six_orders(self):
        cases = self.result["cases"]
        self.assertEqual(len(cases), 756)
        for pair in feed.PAIRS:
            for a, b in feed.matched(pair):
                day = cases[pair + "/" + a["date"]]
                self.assertEqual([Fraction(day[k]) for k in ("capital", "exposure", "selection")],
                                 by_order(a, b))
                self.assertEqual(day["net"], a["nav"] - b["nav"]
                                 - a["opening"]["nav"] + b["opening"]["nav"])

    def test_opening_and_execution(self):
        totals = self.result["summary"]
        late = totals["B-H/PLAN_CLOSE_3"]
        self.assertEqual(late["opening"], totals["B-H/MODEL"]["net"])
        self.assertEqual(late["opening"], 3_541_761_767)
        self.assertEqual(late["before_execution"], -826_075_000)
        self.assertEqual(late["gap"] + late["fee"], -1_117_416_577)
        self.assertEqual(late["net"], 291_341_577)
        self.assertEqual([k for k, s in totals.items() if s["execution_flip"]],
                         ["B-H/PLAN_CLOSE_3"])
        full = totals["B-H/ALL"]
        self.assertEqual(full["net"], late["closing"])
        self.assertEqual(full["net"], 3_833_103_344)
        self.assertEqual(full["selection_dates"]["positive"],
                         ["2020-11-05", "2020-12-15", "2020-03-19"])

    def test_long_fraction(self):
        totals = self.result["summary"]
        for pair in feed.PAIRS:
            for key in ("capital", "exposure", "selection"):
                early, late, full = [read_fraction(totals[pair + "/" + w][key])
                                     for w in feed.WINDOWS]
                self.assertEqual(early + late, full)

    def test_zero_equity(self):
        # Продажа одной акции за 0,99 USD при отметке 1 USD, затем выплата старого права
        left = dict(previous="2020-01-02", date="2020-01-03", phase=feed.EARLY,
                    opening=dict(nav=2_000_000, equity=1_000_000), equity=0,
                    nav=1_989_703, price_change=-10_000, earned=0, fee=297, assets={
                        "A": dict(h=1, l=0, sent=-1, q=-1, m=1_000_000, p=990_000,
                                  v=None, earned=0, paid=0, fee=297),
                        "B": dict(h=0, l=0, sent=0, q=0, m=None, p=None, v=None,
                                  earned=0, paid=45_000, fee=0),
                    })
        right = dict(left, opening=dict(nav=2_000_000, equity=0), nav=2_000_000,
                     price_change=0, fee=0, assets={})
        self.assertEqual(attribution(left, right),
                         dict(capital="UNKNOWN", exposure="UNKNOWN", selection="UNKNOWN",
                              gap=10_000, fee=297, earned=0, net=-10_297))

    def test_inconsistent_pair(self):
        a, b = next(feed.matched("B-H"))
        with self.assertRaises(ValueError):
            attribution(a, dict(b, nav=b["nav"] + 1))
        with self.assertRaises(ValueError):
            attribution(a, dict(b, date=b["previous"]))
        asset = next(k for k, row in a["assets"].items() if row["l"])
        changed = dict(a["assets"])
        changed[asset] = dict(changed[asset], v=None)
        with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
            attribution(dict(a, assets=changed), b)
