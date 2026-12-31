"""Вымышленные состояния и прямой расчет по исходам"""

import sys
import unittest
from copy import deepcopy
from fractions import Fraction as Q
from itertools import product
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r151 import feed
from r151.results.astra.api import radius, _lines
from r151.results.astra.run import inspect


def sample(z, m, n, frozen, *, e="0", due=".75", past=".75") -> dict:
    z = tuple(Q(t) for t in z) + (None,) * len(frozen)
    m, n = tuple(m) + (0,) * len(frozen), tuple(n) + (0,) * len(frozen)
    values = (Q(0),) * (len(z) - len(frozen)) + tuple(map(Q, frozen))
    total = sum(values, Q(0))
    free = 1 - total - Q(e) - sum(p * v for p, v in zip(z, m, strict=True) if p is not None)
    return dict(z=z, m=m, frozen=values, C=total, e=Q(e), free0=free, due=Q(due),
                past=Q(past), plans={"K": dict(n=n, status="UNKNOWN" if total else "FULL")})


def realize(row, filled, shifts):
    """Деньги и стоимость непосредственно после одного конкретного исполнения"""
    f = Q(".001")
    free = row["free0"]
    proceeds = row["e"]
    positions = [x * (1 + t) for x, t in zip(row["frozen"], shifts, strict=True)]
    capital = 1 - row["C"] + sum(positions)
    for z, m, j in zip(row["z"], row["m"], filled, strict=True):
        if z is None:
            continue
        free -= (1 + f) * z * max(0, j - m)
        proceeds += z * max(0, m - j)
        positions.append(j * z)
    cash = free + (1 - f) * proceeds
    x, h = sum(positions), max(positions)
    a = cash + x
    rest = Q(".75") * (x - h)
    return dict(free=free, due=cash + rest - row["due"],
                past=cash + (1 - f) * rest - row["past"],
                current=cash + (1 - f) * rest - Q(".75") * capital,
                issuer=a / 10 - h, stocks=Q(".8") * a - x)


class TestRadius(unittest.TestCase):
    def test_synchronous_blind_spot_and_exact_edge(self):
        r = sample([".01"], [0], [1], [".092", ".07"])
        saved = deepcopy(r)
        n = r["plans"]["K"]["n"]
        d = Q(1, 10)
        for t in (-d, d):
            self.assertGreater(min(realize(r, n, (0, t, t)).values()), 0)
        self.assertEqual(realize(r, n, (0, d, -d))["issuer"], Q("-.000981"))
        edge = radius(r, "K")
        self.assertEqual(edge, Q(7999, 89800))
        if edge is None:
            self.fail("Ожидалась точная граница")
        self.assertEqual(min(feed.scores(r, n, edge).values()), 0)
        self.assertLess(feed.scores(r, n, Q(7999, 89800) + Q(1, 10**18))["issuer"], 0)
        self.assertEqual(r, saved)

    def test_six_minima_independent_fills(self):
        r = sample([".02", ".01", ".01"], [4, 3, 0], [2, 2, 2],
                   [".056", ".025"], e=".12")
        n = r["plans"]["K"]["n"]
        for d in (Q(0), Q(1, 10), Q(1, 2), Q(1)):
            outcomes = [realize(r, (a, b, c, 0, 0), (0, 0, 0, x, y))
                        for a, b, c, x, y in product((2, 3), (2, 3), range(3), (-d, d), (-d, d))]
            expected = {key: min(item[key] for item in outcomes) for key in feed.CHECKS}
            self.assertEqual(feed.scores(r, n, d), expected)
            self.assertEqual({key: min(a - s * d for a, s in lines)
                              for key, lines in _lines(r, n).items()}, expected)

    def test_old_deadlines_after_largest_changes(self):
        r = sample([".038"], [1], [1], [".04"], due=".946", past=".945976")
        self.assertEqual(radius(r, "K"), Q(1, 5))
        margins = feed.scores(r, (1, 0), Q(1, 5))
        self.assertEqual((margins["due"], margins["past"]), (0, 0))

    def test_moving_start_after_largest_changes(self):
        r = sample([".08"] * 8 + [".035"], [1] * 9, [1] * 9, [".075"],
                   due=".60", past=".60")
        boundary = (Q(".25") + Q(".74925") * Q(".675") - Q(".75")) / Q(".05625")
        self.assertGreater(boundary, Q(1, 15))
        self.assertEqual(radius(r, "K"), boundary)
        s = feed.scores(r, r["plans"]["K"]["n"], boundary)
        self.assertEqual(s["current"], 0)
        self.assertGreater(min(v for k, v in s.items() if k != "current"), 0)

    def test_stocks_at_boundary(self):
        r = sample([], [], [], [".039"] * 20, due=".6", past=".6")
        self.assertEqual(radius(r, "K"), Q(5, 39))

    def test_zero_refusal_and_override(self):
        held = sample([".10"], [1], [1], [".04"])
        self.assertEqual(radius(held, "K"), Q(0))
        buy = sample([".10"], [0], [1], [".04"])
        self.assertIsNone(radius(buy, "K"))
        self.assertEqual(radius(buy, "K", (0, 0)), Q(1))
        self.assertIsNone(radius(buy, "K"))
        with self.assertRaises(ValueError):
            radius(buy, "K", (0, 1))

    def test_four_bands_and_nonzero_at_exact_primary(self):
        fail = sample([".10"], [0], [1], [".04"])
        small = sample([".01"], [0], [1], [".092", ".07"])
        # Продажа другой бумаги дает комиссию 0,00001. Запас выпуска 0,0005 − 0,005d
        exact = sample([".099499", ".01"], [1, 1], [1, 0], [".05"])
        wide = sample([".01"], [0], [1], [".02"])
        self.assertEqual(radius(exact, "K"), feed.PRIMARY)
        self.assertEqual([inspect(r, "K") for r in (fail, small, exact, wide)], [
            ("fail_zero", True, False), ("below_10", True, False),
            ("from_10_to_100_open", True, True), ("at_100", True, True)])
        held = sample([".01"], [1], [1], [".02"])
        self.assertEqual(inspect(held, "K"), ("at_100", False, True))

    def test_no_frozen_and_issuer_specific_sale(self):
        r = sample([".01", ".01"], [10, 2], [9, 1], [])
        self.assertIsNone(radius(r, "K"))
        self.assertEqual(radius(r, "K", (10, 2)), Q(1))
        r = sample([".01"], [0], [1], [], e=".99")
        self.assertIsNone(radius(r, "K"))


if __name__ == "__main__":
    unittest.main()
