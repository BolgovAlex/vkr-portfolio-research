"""Независимые проверки по календарю, полным четверкам и равенству порогам"""

from copy import deepcopy
from decimal import Decimal as D, localcontext
from fractions import Fraction as F
from itertools import product
from math import comb, prod
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r193 import feed
from r193.results.astra import api


def _direct_six(ratios):
    # Прямые четверки стартов, сравнение числителей и знаменателей без сортировки
    blocks = []
    for i in range(24):
        x = prod((ratios + ratios)[i:i + 6])
        blocks.append((x.numerator, x.denominator))
    below = above = 0
    for (a, b), (c, d), (e, f), (g, h) in product(blocks, repeat=4):
        num, den = a * c * e * g, b * d * f * h
        below += 40401 * num <= 40000 * den
        above += 40000 * num >= 40401 * den
    return below, 24 ** 4 - below - above, above


class BlockTests(unittest.TestCase):
    def test_calendar_and_full_six(self):
        books = feed.books()
        saved = deepcopy(books)
        h = books["H"]["nav"]
        dates = feed.intervals(books["H"])
        self.assertEqual((dates[0][0], dates[-1][1]), ("2017-04-03", "2019-04-01"))
        for name in feed.CONTROLS:
            with self.subTest(control=name), localcontext() as ctx:
                ctx.prec = 70
                r = api.blocks(books["H"], books[name])
                m = books[name]["nav"]
                ratios = [F(h[b]) / F(h[a]) * F(m[a]) / F(m[b]) for a, b in dates]
                logs = [(D(x.numerator) / x.denominator).ln() for x in ratios]
                self.assertEqual(r["status"], "PASS")
                self.assertEqual(r["mean_bp"], format(10000 * sum(logs) / 24, ".18f"))
                six = r["lengths"]["6"]
                counts = tuple(six[k] for k in ("below", "inside", "above"))
                self.assertEqual(counts, _direct_six(ratios))
                if name == "M1":
                    self.assertEqual(counts, (0, 331776, 0))
                    self.assertEqual((six["low_start"], six["high_start"]), (19, 4))
                    self.assertEqual(r["lengths"]["3"]["inside"], 110075314176)
                    self.assertEqual(r["lengths"]["12"]["inside"], 576)
                for k, s in r["lengths"].items():
                    length = int(k)
                    means = [
                        10000 * sum((logs + logs)[i:i + length]) / length
                        for i in range(24)
                    ]
                    self.assertEqual(s["total"], 24 ** (24 // length))
                    self.assertEqual(s["inside"] + s["outside"], s["total"])
                    self.assertEqual(s["all_inside"], name == "M1")
                    self.assertEqual(s["low_bp"], format(min(means), ".18f"))
                    self.assertEqual(s["high_bp"], format(max(means), ".18f"))
                    for side in ("low", "high"):
                        self.assertEqual(s[side + "_starts"], [s[side + "_start"]] * (24 // length))
                        self.assertEqual(s[side + "_bp"], format(means[s[side + "_start"]], ".18f"))
        self.assertEqual(books, saved)

    def test_equal_edges_and_duplicate_products(self):
        # Степени -1, 0, 0, 1 дают производящий многочлен (1 + z)^16 / z^8
        counts = api._counts([F(200, 201), F(1), F(1), F(201, 200)], 4)
        one_side = sum(comb(16, j) for j in range(7))
        self.assertEqual(counts["total"], 4 ** 8)
        self.assertEqual(counts["below"], one_side)
        self.assertEqual(counts["above"], one_side)
        self.assertEqual(counts["inside"], 4 ** 8 - 2 * one_side)
        self.assertEqual(counts["equal_low"], comb(16, 6))
        self.assertEqual(counts["equal_high"], comb(16, 10))

    def test_strict_interior_before_rounding(self):
        eps = F(1, 10 ** 100)
        limits = [F(200, 201), F(201, 200)]
        self.assertFalse(api._counts(limits, 1)["all_inside"])
        self.assertTrue(api._counts([limits[0] + eps, limits[1] - eps], 1)["all_inside"])

    def test_unknown_and_stop(self):
        data = feed.books()
        h, m = data["H"], data["M1"]
        day = feed.intervals(h)[0][0]
        m["nav"][day] = None
        self.assertEqual(api.blocks(h, m)["status"], "UNKNOWN")
        m["nav"][day] = D(0)
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.blocks(h, m)
        m["signals"][1]["execution"] = day
        with self.assertRaisesRegex(ValueError, "^STOP intervals"):
            api.blocks(h, m)


if __name__ == "__main__":
    unittest.main()
