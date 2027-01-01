"""Проверка порогов по полному календарю и точным равенствам"""

from dataclasses import replace
from decimal import Decimal as D, localcontext
from fractions import Fraction as F
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r194 import feed
from r194.results.astra import api


class FrontierTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.books = feed.books()
        cls.results = {
            key: api.frontier(cls.books[key[0]], cls.books[key[2]]) for key in feed.PAIRS
        }

    def test_h_m_and_single_start(self):
        r = self.results["H-M"]
        self.assertEqual(r["minimum"]["positive"], 15)
        self.assertEqual(r["minimum"]["inside"], 12)
        for key, n, i, j in (("positive", 36, 0, 14), ("inside", 66, 11, 22)):
            e = r["evidence"][key]
            self.assertEqual(e["windows"], n)
            bad = e["counterexample"]
            self.assertEqual((bad["i"], bad["j"]), (i, j))
            self.assertTrue(r["suffix"]["from_minimum"][key]["all"])
        me = self.results["M-E"]
        self.assertEqual([me["years"][str(y)]["above"] for y in (20, 21, 22)], [3, 1, 1])
        self.assertEqual(me["minimum"]["above"], 22)
        self.assertEqual(me["evidence"]["above"]["windows"], 1)

    def test_against_all_pairs_of_dates(self):
        # Независимый эталон только в тесте, пороги в двенадцатых степенях
        for pair, result in self.results.items():
            left, right = self.books[pair[0]], self.books[pair[2]]
            failed = {k: [] for k in api.RULES}
            for years in range(1, 23):
                ratios = []
                for i in range(23 - years):
                    j = i + years
                    p = left[j].nav * right[i].nav / (left[i].nav * right[j].nav)
                    ratios.append(p)
                    hi = F(201, 200) ** years
                    lo = 1 / hi
                    ok = dict(positive=p > 1, negative=p < 1, above=p > hi,
                              below=p < lo, inside=lo < p < hi)
                    for key, passes in ok.items():
                        if not passes:
                            failed[key].append((i, j))
                r = result["years"][str(years)]
                self.assertEqual(r["n"], len(ratios))
                for key, bad in failed.items():
                    self.assertEqual(r[key], len(ratios) - sum(j - i == years for i, j in bad))
                self.assertEqual(r["positive"] + r["negative"] + r["tied"], r["n"])
                self.assertEqual(r["above"] + r["below"] + r["inside"] + r["boundary"], r["n"])
                with localcontext() as ctx:
                    ctx.prec = 70
                    for side, p in (("low", min(ratios)), ("high", max(ratios))):
                        value = 10000 * (D(p.numerator).ln() - D(p.denominator).ln()) / years
                        self.assertEqual(r[side + "_bp"], format(value, ".18f"))
                        self.assertEqual(r[side + "_i"], ratios.index(p))
            for key, bad in failed.items():
                longest = max((j - i for i, j in bad), default=0)
                expected = longest + 1 if longest < 22 else None
                self.assertEqual(result["minimum"][key], expected)
                if bad:
                    witness = result["evidence"][key]["counterexample"]
                    self.assertEqual((witness["i"], witness["j"]),
                                     min((i, j) for i, j in bad if j - i == longest))
            suffix = result["suffix"]
            self.assertEqual(suffix["n"], 23)
            for i, row in enumerate(suffix["rows"]):
                months = 270 - 12 * i
                self.assertEqual((row["i"], row["j"], row["months"]), (i, 23, months))
                p = left[23].nav * right[i].nav / (left[i].nav * right[23].nav)
                power = p ** 12
                hi = F(201, 200) ** months
                self.assertEqual(row["band"] == "above", power > hi)
                self.assertEqual(row["band"] == "below", power < 1 / hi)
                self.assertEqual(row["band"] == "inside", 1 / hi < power < hi)

    def test_ties_boundaries_and_first_violation(self):
        self.assertEqual(api._violation([3, 3, 4, 4]), (0, 1))
        self.assertIsNone(api._violation([1, 2, 3]))
        base = self.books["H"]
        flat = api.frontier(base, base)
        self.assertIsNone(flat["minimum"]["positive"])
        self.assertIsNone(flat["minimum"]["negative"])
        self.assertEqual(flat["minimum"]["inside"], 1)
        self.assertEqual(flat["evidence"]["inside"]["windows"], 253)
        self.assertIsNone(flat["evidence"]["inside"]["counterexample"])
        for rate, side in ((F(201, 200), "above"), (F(200, 201), "below")):
            other = tuple(replace(v, nav=v.nav * rate ** i) for i, v in enumerate(base))
            test = api.frontier(other, base)
            self.assertEqual(sum(r["boundary"] for r in test["years"].values()), 253)
            self.assertIsNone(test["minimum"][side])
            self.assertIsNone(test["minimum"]["inside"])

    def test_stop(self):
        h = self.books["H"]
        for invalid in (h[:-1], (replace(h[0], nav=F(0)),) + h[1:],
                        (replace(h[0], date=""),) + h[1:]):
            with self.assertRaisesRegex(ValueError, "^STOP"):
                api.frontier(h, invalid)


if __name__ == "__main__":
    unittest.main()
