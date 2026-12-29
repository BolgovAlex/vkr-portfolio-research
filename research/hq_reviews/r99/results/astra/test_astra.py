"""Малые примеры и независимый способ проверки по сжатым таблицам"""

from bisect import bisect_right
import csv
from itertools import product
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import run
from astra_gap import bounds, gap, Grid, PAIRS, REGIONS


class Small(unittest.TestCase):
    def test_strict_jump_across_zero(self):
        for sign in (1, -1):
            # В допустимых точках возможны только -1 и +1
            r = bounds(["FAIL", 2, 1], sign, [None, -2*sign, 0], [None, 0, 0], "ALL")
            self.assertEqual((r["min_micro"], r["max_micro"]), (-1, 1))
            self.assertEqual((r["equality"], r["opposite"]), ("NO", "YES"))
            self.assertIsNone(r["equal_y"])

    def test_touch_without_reversal(self):
        r = bounds(["FAIL", 2, 1], 2, [None, -2, 0], [None, 0, 0], "ALL")
        self.assertEqual((r["equal_x"], r["equal_y"]), (1, 2))
        self.assertEqual((r["loss_of_strict"], r["opposite"]), ("YES", "NO"))
        d = bounds(["FAIL", 2, 1], 2, [None, -2, 0], [None, 0, 0], "DIAGONAL")
        self.assertEqual((d["loss_of_strict"], d["min_micro"]), ("NO", 2))

    def test_plateau_and_coincident_jumps(self):
        side = {"H": [None, 10, 10, 0], "B": [None, 10, 10, 0], "M": [None, 3, 3, 0]}
        grid = Grid("test", {"B": 103, "H": 100, "M": 90}, ["FAIL", 3, 1, 1], side, side)
        for region, witness in (("ALL", (1, 3)), ("DIAGONAL", (2, 2))):
            r = gap(grid, "B-H", region)
            for tag in ("min", "max"):
                self.assertEqual(r[tag+"_micro"], 3)
                self.assertEqual((r[tag+"_x"], r[tag+"_y"]), witness)
            self.assertEqual(r["loss_of_strict"], "NO")

    def test_exhaustive_four_depths(self):
        # Прямой перебор только на вымышленной сетке 4 на 4
        for floor in (["FAIL", 3, 2, 1], ["FAIL", 1, 1, 1], ["FAIL"]*3+[3]):
            for a, b, c, d in product((-3, -1, 0, 2), repeat=4):
                buy, sell = [None, a, b, 0], [None, c, d, 0]
                for region in REGIONS:
                    points = [(1+buy[x]+sell[y], x, y)
                              for x, lo in enumerate(floor) for y in range(1, 4)
                              if isinstance(lo, int) and y >= lo
                              and (region == "ALL" or x == y)]
                    v = bounds(floor, 1, buy, sell, region)
                    for tag, fn in (("min", min), ("max", max)):
                        self.assertEqual((v[tag+"_micro"], v[tag+"_x"], v[tag+"_y"]),
                                         fn(points, key=lambda p: p[0]))
                    ties = [(x, y) for z, x, y in points if z == 0]
                    self.assertEqual((v["equal_x"], v["equal_y"]), min(ties, default=(None, None)))
                    self.assertEqual(v["equality"] == "YES", bool(ties))
                    self.assertEqual(v["opposite"] == "YES", any(z < 0 for z, x, y in points))

    def test_empty_is_not_unknown(self):
        for reason in ("FAIL", "UNKNOWN"):
            v = bounds([reason], 1, [None], [None], "ALL")
            self.assertEqual(v["status"], reason)
            self.assertEqual(v["equality"], "UNKNOWN")
            self.assertIsNone(v["min_micro"])

    def test_nesting(self):
        def row(x, y):
            return dict(x_lo=str(x), x_hi=str(x), u="2", status="PASS", y_min=str(y))
        with self.assertRaises(ValueError):
            run.expand_frontier([row(0, 2), row(1, 1), row(2, 2)])


def oracle(tables, year, pair):
    """Каждый прямоугольник проверяем по изменениям цен, без массива целых глубин"""
    a, b = pair.lower().split("-")
    nav = {r["model"].lower(): int(r["nav_micro"]) for r in tables["years"] if r["year"] == year}
    spans = [(int(r["x_lo"]), int(r["x_hi"]), int(r["y_min"]))
             for r in tables["frontier"] if r["year"] == year and r["status"] == "PASS"]

    def series(side):
        data = {int(r["depth"]): int(r[a+"_micro"])-int(r[b+"_micro"])
                for r in tables["costs"] if r["year"] == year and r["side"] == side}
        keys = sorted(data)

        def at(depth):
            ix = bisect_right(keys, depth)-1
            if ix < 0:
                raise ValueError("Нет начальной глубины")
            return data[keys[ix]]
        return keys, at

    xs, buy = series("BUY")
    ys, sell = series("SELL")
    base = nav[a]-nav[b]
    diag_start = min(max(l, y) for l, h, y in spans if h >= y)
    cuts = sorted({diag_start, *[d for d in xs+ys if d >= diag_start]})
    diagonal = [(base-buy(d)-sell(d), d, d) for d in cuts]
    out = {}
    for tag, s in (("min", 1), ("max", -1)):
        out["DIAGONAL", tag] = min(diagonal, key=lambda t: s*t[0])
        ranked = sorted(ys, key=lambda d: -s*sell(d))
        candidates = []
        for l, h, y in spans:
            left = [l]+xs[bisect_right(xs, l):bisect_right(xs, h)]
            x = max(left, key=lambda d: s*buy(d))
            # Берем первую допустимую точку в порядке эффекта и учитываем плато на срезе
            other = next((v for v in ranked if v >= y), y)
            z = max((y, other), key=lambda d: s*sell(d))
            candidates.append((base-buy(x)-sell(z), x, z))
        out["ALL", tag] = min(candidates, key=lambda t: s*t[0])
    return out


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables = run.load(ROOT)
        cls.results = run.analyze(cls.tables)

    def test_extrema_by_rectangles(self):
        rows = {(r["year"], r["pair"], r["region"]): r for r in self.results["gaps"]}
        self.assertEqual(len(rows), 18)
        for year in run.YEARS:
            for pair in PAIRS:
                for (region, tag), expected in oracle(self.tables, year, pair).items():
                    row = rows[year, pair, region]
                    self.assertEqual((row[tag+"_micro"], row[tag+"_x"], row[tag+"_y"]), expected)
                    self.assertEqual((row["equality"], row["opposite"]), ("NO", "NO"))

    def test_leads_and_symmetry(self):
        all_rows = [r for r in self.results["leaders"] if r["region"] == "ALL"]
        self.assertEqual([r["shrink_micro"] for r in all_rows], [599820, 82891311, 9627975])
        self.assertEqual([r["leader"] for r in all_rows], ["H", "B", "H"])
        self.assertTrue(all(r["order_preserved"] == "YES" for r in self.results["leaders"]))
        index = {(r["year"], r["pair"]): r for r in self.results["restricted"]}
        self.assertEqual(index["2020", "B-H"]["left_loss_micro"], 17595277)
        self.assertGreater(index["2019", "H-M"]["pareto_min_micro"], all_rows[0]["initial_lead_micro"])

    def test_separate_minima(self):
        by_pair = {(r["year"], r["pair"]): r for r in self.results["independent"]}
        r = by_pair["2021", "B-H"]
        self.assertEqual(r["min_sum_excess_micro"], 689306)
        self.assertLess(r["shared_min_micro"], r["diff_of_minima_micro"])
        self.assertLess(r["diff_of_minima_micro"], r["shared_max_micro"])
        self.assertEqual((r["joint_minima"], r["attainable_diff"]), ("NO", "NO"))
        self.assertEqual(by_pair["2019", "B-H"]["joint_minima"], "YES")
        for r in by_pair.values():
            self.assertLessEqual(r["separate_lower_micro"], r["shared_min_micro"])
            self.assertGreaterEqual(r["separate_upper_micro"], r["shared_max_micro"])

    def test_demo_cases(self):
        self.assertEqual(len(self.results["points"]), 30)
        for y in run.YEARS:
            points = {r["case"]: r for r in self.results["points"] if r["year"] == y}
            for c in ("FULL", "EQUAL", "LEFT", "BOTTOM"):
                self.assertEqual(points[c]["status"], "PASS")
            self.assertEqual(points["BELOW"]["status"], "FAIL")
            self.assertEqual(points["BELOW"]["x"]+1, points["EQUAL"]["x"])
            for p in points.values():
                if p["status"] != "PASS":
                    self.assertIsNone(p["BH_micro"])
            for r in self.tables["years"]:
                if r["year"] == y:
                    self.assertEqual(int(r["nav_micro"]), points["FULL"][r["model"]+"_micro"])

    def test_missing_frontier_end_to_end(self):
        tables = run.load(ROOT)
        for r in tables["frontier"]:
            if r["year"] == "2020" and r["status"] == "PASS":
                r.update(status="UNKNOWN", y_min="")
        tables["costs"] = [c for c in tables["costs"] if c["year"] != "2020"]
        for p in tables["points"]:
            if p["year"] == "2020" and p["case"] in ("EQUAL", "BELOW", "LEFT", "BOTTOM"):
                p.update(x="", y="")
        with TemporaryDirectory() as tmp, patch.object(run, "load", return_value=tables):
            out = Path(tmp)/"new"
            info = run.run(ROOT, out)
            self.assertEqual((info["status"], info["confirmed"]), ("UNKNOWN", 12))
            self.assertIn("FRONTIER", (out/"section.md").read_text(encoding="utf-8"))
            with (out/"gaps.csv").open(encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
            for r in rows:
                if r["year"] == "2020":
                    self.assertEqual((r["min_micro"], r["equality"], r["status"]), ("", "UNKNOWN", "UNKNOWN"))
                else:
                    self.assertEqual(r["status"], "PASS")
            with (out/"points.csv").open(encoding="utf-8") as f:
                demo = {r["case"]: r for r in csv.DictReader(f) if r["year"] == "2020"}
            self.assertEqual(demo["D100"]["status"], "FAIL")
            self.assertEqual(demo["EQUAL"]["status"], "UNKNOWN")

    def test_single_blank_cost_is_local(self):
        tables = run.load(ROOT)
        r = next(r for r in tables["costs"] if r["year"] == "2020" and r["side"] == "BUY")
        r["b_micro"] = ""
        grid = run.build(tables, "2020")
        rows = {(r["pair"], r["region"]): r for r in run.panel(grid)}
        self.assertEqual(rows["B-H", "ALL"]["reason"], "BUY")
        self.assertEqual(rows["B-M", "ALL"]["status"], "UNKNOWN")
        self.assertEqual(rows["B-H", "DIAGONAL"]["status"], "PASS")
        self.assertEqual(rows["H-M", "ALL"]["status"], "PASS")
