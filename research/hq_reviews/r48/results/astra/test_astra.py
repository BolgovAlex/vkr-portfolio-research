"""Авторские проверки R48. Запуск из корня с каталогом результата"""

import csv
import sys
import unittest
from fractions import Fraction as F
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from geometry import scan
from sizing import Cell, PAIRS, PAYOUTS, SCOPE, UNIT, load_pins, micro, partition
from value import at, value_books

OUT = HERE / "output"


def certify(a, b, sign, t, lower, strict):
    """Проверка каждой пары интервалов через верхнюю оценку линейной формы"""
    weights = list(zip(a.plan.weights, b.plan.weights, strict=True))
    normals = {(F(1), F(0)), (F(0), F(1))}
    for x, y in weights:
        if x and y:
            normals.update([(F(1), -F(x,y)), (F(y,x), F(-1))])
    forms = {(F(0), F(0)), (F(sign), F(-sign))}
    forms.update((k*u, k*v) for u, v in normals for k in (-1, 1))
    supports = [(u, v, t * sum(max(0, u*x + v*y) for x, y in weights))
                for u, v in sorted(forms)]

    def bound(x, y, u, v):
        return u * (x.hi if u >= 0 else x.lo) + v * (y.hi if v >= 0 else y.lo)

    for i, x in enumerate(a.plan.cells):
        for j, y in enumerate(b.plan.cells):
            target = sign * (a.offsets[i] - b.offsets[j]) - lower
            for u, v, h in supports:
                if h + bound(x, y, -u, -v) < 0:
                    break
                rhs = h + bound(x, y, sign - u, -sign - v)
                if rhs < target or (rhs == target and (not strict or h > 0)):
                    break
            else:
                raise AssertionError((i, j, sign, t, lower))


def cell(lo, hi, strict=False):
    return Cell(F(lo), F(hi), strict, ())


class Small(unittest.TestCase):
    def test_floor_simultaneous_and_zero(self):
        cells = partition(40012, [("A", 2, 1), ("B", 2, 1)], 40012)
        self.assertEqual([(i.lo, i.hi, i.strict, i.sizes) for i in cells],
                         [(0, 0, False, (2, 2)), (0, 20006, True, (1, 1)),
                          (20006, 40012, True, (0, 0))])

    def test_sign_jump_skips_zero(self):
        # До 1 включительно разность -1-x, правее она 4-x
        h, _ = scan([2], [0], [cell(0, 1), cell(1, 2, True)], [cell(0, 0)], [-1, 4], [0])
        self.assertNotIn("EQUAL", h)
        self.assertEqual((h["SUP"].value, h["SUP"].attained), (3, False))
        self.assertEqual((h["INF"].value, h["INF"].attained), (-2, True))
        self.assertEqual((h["REVERSE"].value, h["REVERSE"].attained), (F(1, 2), False))

    def test_tangent_and_parallel(self):
        h, _ = scan([2], [0], [cell(0, 1), cell(1, 2, True)], [cell(0, 0)], [1, 3], [0])
        self.assertNotIn("REVERSE", h)
        self.assertEqual((h["EQUAL"].value, h["EQUAL"].attained), (F(1, 2), True))
        h, _ = scan([1, 2, 0], [2, 4, 0], [cell(0, 3)], [cell(0, 6)], [-1], [0])
        self.assertEqual(h["EQUAL"].value, F(1, 3))
        self.assertEqual(h["SUP"].value, 2)
        h, _ = scan([0], [0], [cell(0, 0)], [cell(0, 0)], [1], [2])
        self.assertEqual(set(h), {"INF", "SUP"})
        self.assertEqual(h["INF"].value, -1)

    def test_touching_cells_do_not_mix(self):
        # При x=y обе комиссии меняются одновременно
        cells = [cell(0, 1), cell(1, 2, True)]
        h, _ = scan([2], [2], cells, cells, [3, 10], [2, 9])
        self.assertEqual((h["INF"].value, h["SUP"].value), (1, 1))
        self.assertNotIn("EQUAL", h)


class Results(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.books = value_books(Path.cwd(), load_pins())
        cls.tables = {}
        for file in OUT.glob("*.csv"):
            with file.open(encoding="utf-8", newline="") as stream:
                cls.tables[file.stem] = list(csv.DictReader(stream))
        cls.vectors = {r["vector_id"]: tuple(F(r[f"z{i}"]) for i in range(14))
                       for r in cls.tables["vectors"]}

    def pair(self, row):
        return [self.books[m, row["payout"]] for m in row["pair"].split("-")]

    def test_certificates_ranges_and_thresholds(self):
        self.assertCountEqual([(r["pair"], r["payout"]) for r in self.tables["ranges"]],
                              [(p, u) for p in PAIRS for u in PAYOUTS])
        for r in self.tables["ranges"]:
            a, b = self.pair(r)
            certify(a, b, 1, F(1), micro(r["inf_usd"]), False)
            certify(a, b, -1, F(1), -micro(r["sup_usd"]), False)
            thresholds = {s["goal"]: s for s in self.tables["thresholds"]
                          if (s["pair"], s["payout"]) == (r["pair"], r["payout"])}
            eq, rev = thresholds["EQUAL"], thresholds["REVERSE"]
            self.assertEqual(eq["inf_t"], rev["inf_t"])
            self.assertEqual((eq["attained"], rev["attained"]), ("1", "0"))
            t = F(eq["inf_t"])
            certify(a, b, 1 if a.base > b.base else -1, t, 0, True)
            self.assertTrue(t < F(rev["feasible_t"]) <= t + F(1, 10**8))

    def test_corners_and_independent(self):
        for r in self.tables["ranges"]:
            a, b = self.pair(r)
            d = [x-y for x, y in zip(a.corners, b.corners, strict=True)]
            self.assertEqual(len(d), 16384)
            self.assertEqual((min(d), max(d)), (micro(r["corner_min_usd"]), micro(r["corner_max_usd"])))
            self.assertEqual((sum(x < 0 for x in d), d.count(0), sum(x > 0 for x in d)),
                             tuple(int(r["corner_" + s]) for s in ("negative", "zero", "positive")))

            def span(book):
                cells = list(zip(book.plan.cells, book.offsets, strict=True))
                return min(v-c.hi for c, v in cells), max(v-c.lo for c, v in cells)
            low_a, high_a = span(a)
            low_b, high_b = span(b)
            self.assertEqual(low_a-high_b, micro(r["independent_inf_usd"]))
            self.assertEqual(high_a-low_b, micro(r["independent_sup_usd"]))

    def test_witnesses(self):
        for rows in self.tables.values():
            self.assertTrue(all(r["scope"] == SCOPE for r in rows))
        fields = {"SHARED_INF": "inf_usd", "SHARED_SUP": "sup_usd",
                  "INDEPENDENT_INF": "independent_inf_usd", "INDEPENDENT_SUP": "independent_sup_usd",
                  "CORNER_MIN": "corner_min_usd", "CORNER_MAX": "corner_max_usd"}
        for r in self.tables["ranges"]:
            w = {(v["case"], v["stage"]): v for v in self.tables["witnesses"]
                 if (v["pair"], v["payout"]) == (r["pair"], r["payout"])}
            self.assertEqual(len(w), 9)
            for name, field in fields.items():
                self.assertEqual(F(w[name, "EXACT"]["difference_usd"]), F(r[field]))
            self.assertEqual(F(w["EQUAL", "EXACT"]["difference_usd"]), 0)
            a, b = self.pair(r)
            self.assertLess((a.base - b.base)*F(w["REVERSE", "INTERIOR"]["difference_usd"]), 0)
            for s in self.tables["thresholds"]:
                if (s["pair"], s["payout"]) == (r["pair"], r["payout"]):
                    stage = "EXACT" if s["goal"] == "EQUAL" else "INTERIOR"
                    self.assertEqual(w[s["goal"], stage]["t"], s["feasible_t"])
                    if stage == "INTERIOR":
                        self.assertEqual(w[s["goal"], "LIMIT"]["t"], s["inf_t"])
        for r in self.tables["witnesses"]:
            if not r["case"].startswith("INDEPENDENT"):
                self.assertEqual(r["left_vector"], r["right_vector"])
            t = F(0)
            for side, book in zip(("left", "right"), self.pair(r), strict=True):
                z = self.vectors[r[side + "_vector"]]
                self.assertTrue(all(0 <= v <= 1 for v in z))
                t = max(t, *z)
                if r["mask"]:
                    self.assertEqual(list(z), [(int(r["mask"]) >> j) & 1 for j in range(14)])
                x = sum(c*w for c, w in zip(z, book.plan.weights, strict=True))
                reserve = sum(q*l*10003 for _, q, l in book.plan.orders)
                cash = book.plan.cash - x
                sizes = [min(q, q*cash//reserve) for _, q, _ in book.plan.orders]
                saved = sum((q-n)*fee for (_, q, _), n, fee in
                            zip(book.plan.orders, sizes, book.commissions, strict=True))
                actual = (book.base + saved - x)/UNIT
                self.assertEqual(actual, F(r[side + "_at_usd"]))
                self.assertEqual(actual, F(r[side + "_nav_usd"]))
                self.assertEqual(tuple(sizes), book.plan.cells[int(r[side + "_cell"])].sizes)
            self.assertEqual(t, F(r["t"]))
            self.assertEqual(F(r["left_nav_usd"])-F(r["right_nav_usd"]), F(r["difference_usd"]))

    def test_interior_example(self):
        z = tuple(F(3, 25) if i == 7 else F(i in [1, 3, 5, 6, 9, 11]) for i in range(14))
        h, m = (self.books[k, "PLAN"] for k in "HM")
        self.assertEqual(h.corners[2754] - m.corners[2754], -71853404)
        self.assertEqual(at(h, z)[2] - at(m, z)[2], -71891858)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        OUT = Path(sys.argv.pop(1))
    unittest.main(verbosity=2)
