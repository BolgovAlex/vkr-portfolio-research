"""Синтетические проверки, без подготовки предложений или решателя"""

import sys
import unittest
from fractions import Fraction as Q
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r170 import feed
from r170.results.astra import api

ZERO = Q(0)
HOLD = Q(".08")
U = Q(".04")
SALE = Q(".879988")
FEE = feed.F * (SALE + U)
FIRST = (ZERO, Q(".038"), Q(".002"))
HEDGE = (ZERO, U, ZERO)
PROTECTED = (Q("-.75"), Q(".3"), ZERO)
WEAK = (Q("-.75"), Q(".2"), Q(".1"))
FLAT = (ZERO,) * 3


def offer(p, theta):
    return dict(p=p, theta=(theta, 1 - theta),
                w=((theta,) + (ZERO,) * 19, (1 - theta,) + (ZERO,) * 19))


def signal(h, b, proposal=None, sale=SALE, target=(HOLD, U, U)) -> dict:
    paths = dict(H=(h,) * 20, B=(b,) * 20)
    book = feed.frame((HOLD, ZERO, ZERO), sale, target)
    final = feed.partial(book, book["d"])
    book["target_risk"] = feed.risk(paths, target) + final["fee"]
    feed.decide(book, paths, lambda *_: proposal)
    return dict(ready=True, paths=paths, books=dict.fromkeys(feed.BOOKS, book))


class Tests(unittest.TestCase):
    def test_strict_rescue_not_minimum(self):
        row = signal(PROTECTED, (Q("-.70"), Q(".2"), ZERO), offer(FIRST, Q("0.5")))
        book = row["books"]["H"]
        self.assertEqual(book["U"], U)
        self.assertEqual(book["prop_risk"], Q(".054") + FEE)
        self.assertEqual(book["witness"]["upper"], Q(".0486") + FEE)
        self.assertEqual(book["witness"]["lower"], Q(".048") + FEE)
        self.assertEqual(api.certify([row])["H"]["positive"], 1)
        self.assertEqual(feed.partial(book, FIRST)["cash"], 0)
        # При меньшем платеже даже полная концентрация на страхующей бумаге не помогает
        smaller = (ZERO, U / 2, ZERO)
        early = feed.partial(book, smaller)
        self.assertGreater(feed.risk(row["paths"], early["y"]) + early["fee"], feed.BUDGET)

    def test_mass_bound_strict_or_unresolved(self):
        edge = (feed.BUDGET - FEE) / Q(".052")
        at = signal(WEAK, FLAT, offer(HEDGE, edge))
        above = signal(WEAK, FLAT, offer(HEDGE, edge + Q(1, 10**25)))
        no_offer = signal(WEAK, FLAT)
        self.assertEqual(at["books"]["H"]["witness"]["lower"], feed.BUDGET)
        stats = api.certify([at, above, no_offer])["H"]
        self.assertEqual((stats["unknown"], stats["dual_stop"], stats["witness"]), (2, 1, 2))

    def test_first_payment_at_budget(self):
        rate = (Q(".06") + FEE - feed.BUDGET) / U
        # На втором этапе доход оставшегося выпуска покрывает комиссию покупки
        law = (Q("-.75"), rate, feed.F)
        row = signal(law, law, offer(HEDGE, Q(1)))
        self.assertEqual(row["books"]["H"]["witness"]["upper"], feed.BUDGET)
        self.assertEqual(api.certify([row])["H"]["alloc"], 1)

    def test_counts_with_empty_full_and_unique(self):
        rows = [
            dict(ready=False, paths={}, books={}),
            signal(FLAT, FLAT, sale=ZERO, target=(HOLD, ZERO, ZERO)),
            signal(FLAT, FLAT, sale=ZERO),
            signal(FLAT, FLAT, sale=1 - HOLD),
            signal(FLAT, FLAT),
            signal(PROTECTED, FLAT, sale=1 - HOLD),
            signal(WEAK, FLAT, target=(HOLD, 2 * U, ZERO)),
            signal(PROTECTED, FLAT, offer(FIRST, Q(1))),
            signal(WEAK, FLAT, offer(HEDGE, Q(1))),
            signal(WEAK, FLAT),
        ]
        for stats in api.certify(rows).values():
            self.assertEqual(stats, dict(
                active=9, prop=4, alloc=1, stop=3, unknown=1, staged=2,
                forced_stop=2, dual_stop=1, witness=2, positive=1,
            ))

    def test_common_threshold_not_separate_minima(self):
        paths = dict(H=((-Q(".04"),),) * 40,
                     B=((-Q(".08"),),) + ((ZERO,),) * 39)
        with self.assertRaisesRegex(ValueError, "общего порога"):
            api._threshold(paths, (Q(1),), Q(".04"))
        t = Q(38, 975)
        self.assertEqual(api._threshold(paths, (Q(1),), Q(58, 975)), (t, t))
        with self.assertRaisesRegex(ValueError, "завышена"):
            api._threshold(paths, (Q(1),), Q(58, 975) + Q(1, 10**25))

    def test_cap_violation_even_when_normalized(self):
        row = signal(WEAK, FLAT, offer(HEDGE, Q(".5")))
        w = row["books"]["H"]["witness"]
        w["w"] = offer(HEDGE, Q(".5") + Q(1, 10**25))["w"]
        with self.assertRaisesRegex(ValueError, "предел массы"):
            api.certify([row])

    def test_linear_minimum_with_ties(self):
        self.assertEqual(api._linear_minimum((3, -1, -1), (2, 1, 1), Q(5, 2)), Q(-1, 2))
        self.assertEqual(api._linear_minimum((2, -3), (0, 0), 0), 0)


if __name__ == "__main__":
    unittest.main()
