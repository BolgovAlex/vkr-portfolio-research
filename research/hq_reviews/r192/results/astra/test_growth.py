"""Нижняя грань B-H, общие законы и численные ничьи"""

from copy import deepcopy
from decimal import Decimal as D, localcontext
from fractions import Fraction as F
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r192 import feed
from r192.results.astra import api


class GrowthTests(unittest.TestCase):
    cells: list[dict]

    @classmethod
    def setUpClass(cls):
        cls.cells = feed.cells()
        cls.vertices = feed.vertices()
        cls.benchmarks = feed.benchmarks()
        cls.result = api.growth(cls.cells, cls.vertices, cls.benchmarks)

    def test_lower_certificate(self):
        # Прямые отношения и нижняя оценка из шести ограничений без поиска вершины
        with localcontext() as ctx:
            ctx.prec = 75
            gap = [10000 * (c["B"]["nav"] / c["H"]["nav"]).ln() for c in self.cells]
            u1, t = (gap[8] + gap[9]) / 2, (gap[8] - gap[9]) / 2
            u2, s = (gap[11] + gap[12]) / 2, (gap[11] - gap[12]) / 2
            v = gap[10] - u2
            u0 = gap[0] - v
            slack = [
                g - (u0, u1, u2)[i // 5] - (v, s, -s, t, -t)[i % 5]
                for i, g in enumerate(gap)
            ]
            self.assertEqual(self.result["B-H"]["low_id"], 85)
            for x, p in zip(slack, self.vertices[85]):
                if p:
                    self.assertLess(abs(x), D("1e-65"))
                else:
                    self.assertGreater(x, 38)
            lower = (u0 + 4 * u1 + 4 * u2) / 9 + v / 2
            self.assertEqual(format(lower, ".40f"), self.result["B-H"]["low"])
            self.assertEqual(format(lower, ".6f"), "184.787572")
            self.assertEqual(sum(g < 0 for g in gap), 2)

    def test_all_witnesses_and_errors(self):
        result = self.result
        with localcontext() as ctx:
            ctx.prec = 75
            for key, ends in result["witnesses"].items():
                for side, w in ends.items():
                    self.assertEqual(w["id"], result[key][side + "_id"])
                    self.assertEqual(w[key], result[key][side])
                    z = self.vertices[w["id"]]
                    for pair in api.PAIRS:
                        x, y = pair.split("-")
                        value = sum(
                            D(p.numerator) / p.denominator *
                            (r[x]["nav"] / (feed.START if y == "C" else r[y]["nav"])).ln()
                            for r, p in zip(self.cells, z)
                        )
                        self.assertEqual(format(10000 * value, ".40f"), w[pair])
                    self.assertLess(abs(D(w["B-H"]) + D(w["K-B"]) - D(w["K-H"])), D("2e-40"))
            for side, err in (("low", "26.554262"), ("high", "49.156612")):
                self.assertEqual(format(D(result["separate"][side]["error_bp"]), ".6f"), err)

    def test_zero_on_common_law(self):
        self.assertEqual(set(self.result["zero_mixtures"]), {"K-C"})
        z = self.result["zero_mixtures"]["K-C"]
        a, b = F(z["low_weight"]), F(z["high_weight"])
        self.assertEqual(a + b, 1)
        self.assertTrue(a > 0 and b > 0)
        mix = tuple(
            a * x + b * y
            for x, y in zip(self.vertices[z["low_id"]], self.vertices[z["high_id"]])
        )
        with localcontext() as ctx:
            ctx.prec = 70
            values = [10000 * (r["K"]["nav"] / feed.START).ln() for r in self.cells]
            self.assertLess(abs(feed.mean(values, mix)), F(1, 10**35))
            for family in self.result["cash_by_family"].values():
                self.assertTrue(D(family["low"]) < 0 < D(family["high"]))

    def test_first_tie_including_tolerance(self):
        rows = deepcopy(self.cells)
        for row in rows:
            row["B"] = row["H"].copy()
        saved = deepcopy(rows)
        r = api.growth(rows, self.vertices, self.benchmarks)
        self.assertEqual(saved, rows)
        self.assertEqual(r["signs"]["B-H"], "ZERO")
        for side in ("low", "high"):
            self.assertEqual(r["B-H"][side + "_id"], 0)
            self.assertEqual(D(r["separate"][side]["error_bp"]), 0)
        self.assertEqual(api._first([2 * api.TOL, api.TOL, F(0)], F(0)), 1)

    def test_incomplete_or_unpaired(self):
        for bad in (self.cells[:-1], self.cells[::-1]):
            with self.assertRaisesRegex(ValueError, "^STOP"):
                api.growth(bad, self.vertices, self.benchmarks)
        rows = deepcopy(self.cells)
        rows[0]["H"]["nav"] = None
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.growth(rows, self.vertices, self.benchmarks)
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.growth(self.cells, self.vertices[:-1], self.benchmarks)


if __name__ == "__main__":
    unittest.main()
