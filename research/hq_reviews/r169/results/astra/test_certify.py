"""Точные искусственные законы с повторяющимися исходами"""

import sys
import unittest
from fractions import Fraction as Q
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r169 import feed
from r169.results.astra import api


def state(h, b) -> dict:
    risk, t = feed.risks(h, b)
    book = dict(
        x=(Q(".08"),), c=(Q(".08"),), e=Q(0),
        losses={"H": h, "B": b}, risk=risk, t=t,
    )
    book["k"] = feed.choose(book)
    return book


def row(book):
    return dict(ready=True, books={k: book for k in feed.BOOKS})


def replicated_es(h, b, weight):
    # Равновероятная развертка на вымышленных законах одинаковой длины
    values = h * weight.numerator + b * (weight.denominator - weight.numerator)
    worst = sorted(values, reverse=True)
    full, part = divmod(len(values), 20)
    return (20 * sum(worst[:full], Q(0)) + part * worst[full]) / len(values)


class MixtureTests(unittest.TestCase):
    def setUp(self):
        self.h = (Q(".04"),) * 40
        self.b = (Q(".08"),) + (Q(0),) * 39

    def test_strict_gap_and_step(self):
        book = state(self.h, self.b)
        self.assertEqual(book["t"], Q(38, 975))
        self.assertEqual(book["risk"]["MAX"], Q(1, 25))
        self.assertEqual(book["risk"]["MIX"], Q(1, 20))
        self.assertEqual(book["risk"]["ROBUST"], Q(58, 975))
        weight = Q(1, 39)
        self.assertEqual(api._weights(self.h, self.b, book["t"]), (Q(58, 975), weight, weight))
        self.assertEqual(replicated_es(self.h, self.b, weight), Q(58, 975))
        self.assertEqual(book["k"]["MAX"], feed.GRID)
        cost = Q(".08") * feed.F
        ceiling = (feed.BUDGET - cost) / (Q(58, 975) - cost)
        self.assertEqual(book["k"]["ROBUST"], int(feed.GRID * ceiling))
        result = api.certify([dict(ready=False, books={}), row(book)])
        for counts in result.values():
            self.assertEqual(counts, dict(
                active=1, certified=1, gap=1, cut=1, mix_cut=1,
                interior=1, equal_worst=0, between=1,
            ))

    def test_adjacent_atom_and_flat_interval(self):
        h, b = (Q(".06"),) * 3, (Q(".01"),) * 3
        book = state(h, b)
        self.assertEqual(api._weights(h, b, book["t"]), (Q(".06"), Q(1, 20), 1))
        counts = api._check(book)
        self.assertTrue(counts["interior"] and counts["equal_worst"])
        self.assertFalse(counts["gap"] or counts["between"])
        self.assertLess(replicated_es(h, b, Q(1, 21)), Q(".06"))
        self.assertEqual(replicated_es(h, b, Q(1, 20)), Q(".06"))

    def test_endpoint_and_exact_mass(self):
        zero = (Q(0),) * 40
        for h, b, weight in ((self.b, zero, 1), (zero, self.b, 0)):
            book = state(h, b)
            self.assertEqual(api._weights(h, b, book["t"])[1:], (weight, weight))
            counts = api._check(book)
            self.assertFalse(counts["interior"] or counts["gap"] or counts["equal_worst"])
        # Ровно 5% сверху, масса на пороге для худшего закона не нужна
        h = (Q(".08"),) * 2 + zero[2:]
        self.assertEqual(api._weights(h, zero, Q(0)), (Q(".08"), 1, 1))

    def test_constant_and_zero_scale(self):
        z = (Q("-.01"),) * 7
        self.assertEqual(api._weights(z, z, z[0]), (z[0], 0, 1))
        self.assertTrue(api._check(state(z, z))["equal_worst"])
        p = feed.trade(state(self.h, self.b), 0)
        fee = p["fee"]
        equal = (fee,) * 40
        risk = dict.fromkeys(feed.ARMS, fee)
        self.assertEqual(api._certificate(equal, equal, fee, risk), (0, 1))

    def test_risk_gap_without_size_change(self):
        book = state(tuple(x / 2 for x in self.h), tuple(x / 2 for x in self.b))
        flags = api._check(book)
        self.assertTrue(flags["gap"])
        self.assertFalse(flags["cut"] or flags["mix_cut"])

    def test_fraction_of_last_atom(self):
        h = (Q(".07"), Q(".05")) + (Q(0),) * 28
        b = (Q(".06"),) * 30
        for weight in (Q(0), Q(2, 9), Q(1, 2), Q(1)):
            tail = api._fill(api._atoms(h, b), weight)
            self.assertEqual(tail, replicated_es(h, b, weight))
        self.assertEqual(api._fill(api._atoms(h, b), Q(1)), Q(19, 300))
        api._check(state(h, b))

    def test_stop_on_invalid_certificate_or_step(self):
        for case in ("threshold", "value", "step"):
            book = state(self.h, self.b)
            if case == "threshold":
                book["t"] += Q(1, 10**25)
            elif case == "value":
                book["risk"]["ROBUST"] -= Q(1, 10**25)
            else:
                book["k"]["ROBUST"] -= 1
            with self.assertRaisesRegex(ValueError, "STOP"):
                api.certify([row(book)])


if __name__ == "__main__":
    unittest.main()
