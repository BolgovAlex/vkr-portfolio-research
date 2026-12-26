"""Авторские проверки из исходных строк, без расчета других ролей"""

import csv
import json
import sys
import unittest
from decimal import Decimal as Dec, localcontext
from fractions import Fraction as Q
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from values import FEES, MODELS, PAIRS, RADII, SCOPE, load, read_inputs
from pairs import ordered, reach, side

ROOT = HERE.parents[4]
OUT = HERE / "output"


def dec(x):
    return Dec(x.numerator) / Dec(x.denominator)


class TestAstra(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        raw = read_inputs(ROOT)
        cls.names, cls.books = load(ROOT)
        cls.raw = {(r["model"], int(r["fee_bp"])): r for r in raw["daily"] if r["date"] == "2020-02-28"}
        cls.units = {(r["model"], r["symbol"]): int(r["shares"]) * int(r["cents"])
                     for r in raw["terminal"]}
        cls.files = {}
        for file in OUT.glob("*.csv"):
            with file.open(encoding="utf-8") as stream:
                cls.files[file.stem] = list(csv.DictReader(stream))

    def cost(self, k, b, name):
        return (10000 - b) * self.units.get((k, name), 0)

    def wealth(self, k, b, drops):
        # Вычитаем из исходной отметки движение цены и расход с уменьшенной оценки
        value = Q(self.raw[k, b]["nav_micro"])
        for name in self.names:
            u = self.units.get((k, name), 0)
            r = drops.get(name, 0)
            value -= u * r + Q(b * u * (10000 - r), 10000)
        return value

    def test_hashes_scopes_status(self):
        names = set()
        for line in (OUT / "sha256.txt").read_text().splitlines():
            digest, name = line.split()
            self.assertEqual(sha256((OUT / name).read_bytes()).hexdigest(), digest)
            names.add(name)
        self.assertEqual(names, {p.name for p in OUT.iterdir()} - {"sha256.txt"})
        for rows in self.files.values():
            for r in rows:
                self.assertEqual((r["scope"], r["valuation"]), (SCOPE, "EXIT_ESTIMATE"))
                keys = r.get("model") or r["pair"]
                statuses = {self.raw[k, int(r["fee_bp"])]["status"] for k in MODELS if k in keys}
                self.assertEqual(r["status"], "PRO_FORMA" if "PRO_FORMA" in statuses else "FIXED")
        summary = json.loads((OUT / "summary.json").read_text())
        self.assertEqual((summary["submission"], summary["depth"]), ("STOP", "UNKNOWN"))
        self.assertEqual(summary["new_orders"] + summary["new_executions"], 0)
        self.assertEqual(len(ElementTree.parse(OUT / "joint.svg").findall(".//{*}polygon")), 2)

    def test_changed_input_stops(self):
        read = Path.read_bytes
        with patch.object(Path, "read_bytes", lambda p: b"" if p.name == "terminal.csv" else read(p)):
            with self.assertRaisesRegex(ValueError, "STOP: .*terminal.csv"):
                load(ROOT)

    def test_single_charge_and_growth(self):
        self.assertEqual(len(self.files["accounts"]), 18)
        for r in self.files["accounts"]:
            k, b = r["model"], int(r["fee_bp"])
            self.assertEqual(self.wealth(k, b, {}), int(r["exit_micro"]))
            self.assertEqual(int(r["mark_micro"]) - int(r["exit_micro"]),
                             b * sum(self.units.get((k, name), 0) for name in self.names))
        for r in self.files["comparisons"]:
            x, _, y = r["pair"]
            b = int(r["fee_bp"])
            start = Q(int(self.raw[x, b]["nav_micro"]), int(self.raw[y, b]["nav_micro"]))
            end = self.wealth(x, b, {}) / self.wealth(y, b, {})
            for key, ratio in (("mark", start), ("exit", end), ("change", end / start)):
                self.assertLess(abs(Dec(r[key + "_bp"]) - 5000 * dec(ratio).ln()), Dec("1e-18"))

    def test_every_bound_and_supporting_sign(self):
        vectors = {r["vector_id"]: r for r in self.files["vectors"]}
        self.assertEqual(len(vectors), 252)
        self.assertEqual({(r["pair"], int(r["fee_bp"]), int(r["r"])) for r in self.files["limits"]},
                         {(p, b, d) for p in PAIRS for b in FEES for d in RADII})
        for row in self.files["limits"]:
            x, _, y = row["pair"]
            b, cap = int(row["fee_bp"]), int(row["r"])
            same = dict.fromkeys(self.names, cap)
            uniform = self.wealth(x, b, same) / self.wealth(y, b, same)
            self.assertEqual(uniform, Q(row["uniform_ratio"]))
            for label, direction in (("min", 1), ("max", -1)):
                vector = vectors[row[label + "_vector"]]
                drops = {n: Q(vector[n]) for n in self.names}
                self.assertTrue(all(0 <= z <= cap for z in drops.values()))
                a, c = self.wealth(x, b, drops), self.wealth(y, b, drops)
                self.assertEqual((a, c), (Q(vector["x_micro"]), Q(vector["y_micro"])))
                ratio = a / c
                self.assertEqual(ratio, Q(row[label + "_ratio"]))
                self.assertLess(abs(Dec(row[label + "_bp"]) - 5000 * dec(ratio).ln()), Dec("1e-18"))
                self.assertGreaterEqual(direction * (uniform - ratio), 0)
                for name, drop in drops.items():
                    coef = direction * (self.cost(x, b, name) - ratio * self.cost(y, b, name))
                    if coef:
                        self.assertEqual(drop, cap if coef > 0 else 0)

    def test_zeros_ties_and_initial_equality(self):
        x, y = self.books[10, "H"], self.books[10, "B"]
        order = ordered(x, y, True)
        self.assertEqual([self.names[i] for i in order[:3]], ["FE", "PEP", "DGX"])
        self.assertEqual(ordered(y, y, True), [i for i, v in enumerate(y.net) if v])
        self.assertEqual(reach(self.names, x, x, 0, "SPARSE", 100)["min_count"], 0)
        for s in (-1, 0, 1):
            self.assertEqual(side(0, 0, s), 0)
            self.assertEqual(side(-2, 1, s), -1)
            self.assertEqual(side(1, -2, s), 1)
            self.assertEqual(side(-2, -2, s), s)
            self.assertEqual(side(1, 0, s), 1)

    def test_thresholds_and_cardinalities(self):
        with localcontext() as ctx:
            ctx.prec = 70
            for key in ("thresholds", "counts"):
                self.assertEqual(len(self.files[key]), 108)
                for row in self.files[key]:
                    self.check_threshold(row)

    def check_threshold(self, row):
        x, _, y = row["pair"]
        b, cap = int(row["fee_bp"]), int(row["cap_bp"])
        a, c = self.wealth(x, b, {}), self.wealth(y, b, {})
        s = {"+delta": 1, "0": 0, "-delta": -1}[row["target"]]
        t = (Dec("1.005").ln() * s / 6).exp()
        base = dec(a) - t * dec(c)
        h = 1 if base > 0 else -1
        self.assertEqual(int(row["start_sign"]), h)
        gains = {n: h * (self.cost(x, b, n) - t * self.cost(y, b, n)) for n in self.names}
        if row["mode"] == "UNIFORM":
            best = sum(gains.values(), Dec(0))
        else:
            best = sum((v for v in gains.values() if v > 0), Dec(0))
        target = abs(base) * 10000
        possible = best * cap >= target
        self.assertEqual(row["result"], "REACHED" if possible else "UNREACHABLE")
        selected = row["symbols"].split()
        gain = sum((gains[n] for n in selected), Dec(0))
        self.assertEqual(Q(row["u_micro"]), sum(self.cost(x, b, n) for n in selected))
        self.assertEqual(Q(row["v_micro"]), sum(self.cost(y, b, n) for n in selected))
        if row["mode"] != "SPARSE":
            for r in RADII:
                self.assertEqual(row["inside_" + str(r)], "YES" if r * best >= target else "NO")
        if not possible:
            self.assertEqual(row["r_lo"] + row["r_hi"], "")
            return
        if row["mode"] == "SPARSE":
            k = int(row["min_count"])
            self.assertEqual(k, len(selected))
            prev = sum(sorted(gains.values(), reverse=True)[:k-1], Dec(0))
            self.assertLess(cap * prev, target)
            self.assertGreaterEqual(cap * gain, target)
        else:
            self.assertLess(abs(gain - best), Dec("1e-48"))
        lo, hi = Q(row["r_lo"]), Q(row["r_hi"])
        self.assertTrue(0 <= lo <= hi <= cap and hi-lo <= Q(1, 10**9))
        if s:
            self.assertTrue(dec(lo) <= target / gain <= dec(hi))
        else:
            self.assertEqual(lo, hi)
            drops = dict.fromkeys(selected, lo)
            self.assertEqual(self.wealth(x, b, drops), self.wealth(y, b, drops))

    def point(self, drops):
        b, h, m = (self.wealth(k, 10, drops) for k in MODELS)
        return (b - m) / 10**6, (h - m) / 10**6

    def support(self, wx, wy, radius):
        x, y = self.point({})
        start = wx * x + wy * y
        total = start
        for name in self.names:
            u, v = self.point({name: radius})
            total += max(0, wx * u + wy * v - start)
        return total

    def test_polygon_vertices_and_complete_faces(self):
        for label in ("FULL", "GRID_500", "BOTH_GE_M", "BOTH_LE_M"):
            rows = [r for r in self.files["polygon"] if r["section"] == label]
            self.assertEqual(len(rows), 20)
            for i, row in enumerate(rows):
                radius = Q(row["r"])
                vertex = Q(row["BM_usd"]), Q(row["HM_usd"])
                self.assertEqual(vertex, self.point(dict.fromkeys(row["at_radius"].split(), radius)))
                nx, ny = int(row["normal_x"]), int(row["normal_y"])
                bound = self.support(nx, ny, radius)
                for r in (rows[i-1], row):
                    self.assertEqual(nx * Q(r["BM_usd"]) + ny * Q(r["HM_usd"]), bound)
                dx, dy = vertex[0] - Q(rows[i-1]["BM_usd"]), vertex[1] - Q(rows[i-1]["HM_usd"])
                self.assertGreater(nx * dy - ny * dx, 0)
                self.assertGreater(nx * int(rows[(i+1) % len(rows)]["normal_y"]) -
                                   ny * int(rows[(i+1) % len(rows)]["normal_x"]), 0)

    def test_joint_minimality_and_common_prices(self):
        self.assertEqual(len(self.files["joint"]), 2)
        for row in self.files["joint"]:
            greater = row["goal"] == "BOTH_GE_M"
            s = 1 if greater else -1
            r = Q(row["r"])
            drops = {n: Q(row[n]) for n in self.names}
            self.assertTrue(min(drops.values()) >= 0 and max(drops.values()) == r)
            x, y = self.point(drops)
            self.assertEqual((x, y), (Q(row["BM_usd"]), Q(row["HM_usd"])))
            self.assertTrue(s * x >= 0 and s * y >= 0)
            wx, wy = s * Q(row["weight_B"]), s * Q(row["weight_H"])
            self.assertEqual(wx + wy, s)
            self.assertTrue(s * wx >= 0 and s * wy >= 0)
            self.assertLess(self.support(wx, wy, 0), 0)
            self.assertEqual(self.support(wx, wy, r), 0)
            self.assertEqual(r - Q(row["max_individual_bp"]), Q(row["extra_bp"]))
            if greater:
                self.assertEqual(x > 0 and y == 0, True)
                self.assertEqual(r, Q(row["H_only_bp"]))
            else:
                self.assertEqual((x, y), (0, 0))
                self.assertEqual(wx / wy, Q(5, 31))
                self.assertGreater(r, Q(row["B_only_bp"]))
                self.assertEqual(len([v for v in drops.values() if 0 < v < r]), 1)
            for model in ("B", "H"):
                entry, = (z for z in self.files["thresholds"] if z["pair"] == model + "-M"
                          and z["mode"] == "BOX" and z["fee_bp"] == "10" and z["target"] == "0")
                need = Q(entry["r_lo"]) if s * int(entry["start_sign"]) < 0 else Q(0)
                self.assertEqual(Q(row[model + "_only_bp"]), need)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        OUT = Path(sys.argv.pop(1))
    unittest.main(verbosity=2)
