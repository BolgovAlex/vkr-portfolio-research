"""Авторские проверки из исходных форм и на малых граничных примерах"""

import csv
import hashlib
import json
import sys
import unittest
from collections import Counter
from fractions import Fraction as F
from itertools import combinations
from math import comb
from pathlib import Path
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from solve import Problem, breaks, cheapest, regions, solve
from source import Form, Key, MODES, SCOPE, TARGETS, prepare, read

OUT = HERE / "output"


def rows(table):
    with (OUT / (table+".csv")).open(encoding="utf-8") as file:
        return list(csv.DictReader(file))


def direct(keys, forms, mode):
    # Без выбора обязательных цен и без отсечений по сумме потерь
    prices = [k for k in keys if k.startswith("P:") and any(f.coeff[k] for f in forms)]
    rights = [k for k in keys if k.startswith("D:")]
    n = 1 << len(prices)
    all_d, no_d = bytearray([1])*n, bytearray([1])*n
    for f in forms:
        start = f.constant + sum(f.coeff[k]*keys[k].value for k in rights)
        missing = sum(max(f.coeff[k], 0)*keys[k].value for k in rights)
        totals: list[int | None] = [start]
        for k in prices:
            c, item = f.coeff[k], keys[k]
            if mode == "OPEN":
                floor = 0 if c >= 0 else None
            else:
                floor = min(c*item.low, c*item.high)
            # Добавляем один бит. Верхняя половина массива фиксирует цену
            free = [x+floor if x is not None and floor is not None else None for x in totals]
            totals = free + [x+c*item.value if x is not None else None for x in totals]
        for i, x in enumerate(totals):
            if x is None or x <= 0:
                all_d[i] = 0
            if x is None or x <= missing:
                no_d[i] = 0
    return prices, all_d, no_d


class TestAstra(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables = read(HERE.parents[4])
        cls.keys, cls.claims = prepare(cls.tables)

    def test_inputs(self):
        permuted = {k: list(reversed(v)) for k, v in self.tables.items()}
        self.assertEqual(prepare(permuted), (self.keys, self.claims))
        for table, field in (("forms", "constant_micro"), ("forms", next(iter(self.keys))),
                             ("keys", "high"), ("positions", "after"), ("allocations", "end_micro")):
            data = [dict(r) for r in self.tables[table]]
            data[0][field] = str(int(data[0][field])+1)
            with self.assertRaisesRegex(ValueError, "STOP"):
                prepare({**self.tables, table: data})
        data = self.tables["keys"]
        with self.assertRaisesRegex(ValueError, "STOP"):
            prepare(dict(self.tables, keys=data[:-1]+data[:1]))
        self.assertEqual(self.claims["BM"].known+self.claims["MH"].known, self.claims["BH"].known)
        self.assertEqual([self.claims[n].known for n in TARGETS["FIVE"]],
                         [2230341413, 61862258, 1904649651, 1975079780, 1902373820])

    def test_all_sizes_and_optima(self):
        frontier = {(r["mode"], r["goal"], int(r["d"])): r for r in rows("frontier")}
        counts = {(r["mode"], r["goal"], int(r["p"])): r for r in rows("counts")}
        rights = [k for k in self.keys if k.startswith("D:")]
        for mode in MODES:
            for goal, names in TARGETS.items():
                prices, all_d, no_d = direct(self.keys, [self.claims[n] for n in names], mode)
                self.assertEqual(all_d, no_d)
                self.assertLessEqual(len(all_d), 2**18)
                by_size = Counter(i.bit_count() for i, good in enumerate(no_d) if good)
                least = min(by_size)
                winners = [tuple(k for j, k in enumerate(prices) if i & (1 << j))
                           for i, good in enumerate(no_d) if good and i.bit_count() == least]
                unit_sets = {tuple(r["keys"].split()) for r in rows("margins")
                             if r["mode"] == mode and r["goal"] == goal}
                self.assertEqual(set(winners), unit_sets)
                z = 22-len(prices)
                for p in range(23):
                    total = sum(v*comb(z, p-s) for s, v in by_size.items() if s <= p <= s+z)
                    for d in range(8):
                        self.assertEqual(int(counts[mode, goal, p]["d"+str(d)]), total*comb(7, d))
                for d in range(8):
                    options = [a+b for a in combinations(rights, d) for b in winners]
                    row = frontier[mode, goal, d]
                    self.assertEqual((int(row["min_prices"]), int(row["count"])), (least, len(options)))
                    self.assertEqual(row["first"].split(), list(min(options)))
                    self.assertEqual(set(row["intersection"].split()), set.intersection(*map(set, options)))

    def test_certificates(self):
        first = {(r["mode"], r["goal"]): set(r["first"].split()) for r in rows("unit")}
        removed = set()
        for table in ("margins", "drop"):
            for r in rows(table):
                mode, goal, name = r["mode"], r["goal"], r["claim"]
                self.assertIn(name, TARGETS[goal])
                values = {k: x.value for k, x in self.keys.items()}
                if table == "margins":
                    fixed = set(r["keys"].split())
                else:
                    k = r["removed"]
                    self.assertIn(k, first[mode, goal])
                    fixed = first[mode, goal]-{k}
                    removed.add((mode, goal, k))
                for part in r["completion"].split():
                    k, value = part.split("=")
                    self.assertNotIn(k, fixed)
                    item = self.keys[k]
                    values[k] = int(value)
                    if k.startswith("D:"):
                        self.assertIn(values[k], (0, item.value))
                    elif mode == "OPEN":
                        self.assertGreaterEqual(values[k], 0)
                    else:
                        self.assertTrue(item.low <= values[k] <= item.high)
                # Одна подстановка для всех счетов, вычитание лишь после оценки
                nav = {(a["model"], a["variant"]): int(a["constant_micro"])+
                       sum(int(a[j])*x for j, x in values.items()) for a in self.tables["forms"]}
                diff = (nav[name[-1], "FULL"]-nav[name[-1], "OLD"] if name.startswith("G_") else
                        nav[name[0], "FULL"]-nav[name[1], "FULL"])
                self.assertEqual(diff, int(r["witness_micro"]))
                self.assertEqual(diff > 0, table == "margins")
                f = self.claims[name]
                if r["bound"] == "UNBOUNDED_BELOW":
                    self.assertEqual((mode, r["minimum_micro"]), ("OPEN", ""))
                    self.assertLess(f.coeff[r["removed"]], 0)
                else:
                    self.assertEqual(int(r["minimum_micro"]), diff)
                    for k, c in f.coeff.items():
                        if k in fixed or not c:
                            continue
                        entry = self.keys[k]
                        if mode == "OPEN" and k.startswith("P:"):
                            self.assertGreater(c, 0)
                            self.assertEqual(values[k], 0)
                        else:
                            self.assertEqual(values[k]*c, min(entry.low*c, entry.high*c))
        self.assertEqual(removed, {(m, g, k) for (m, g), keys in first.items() for k in keys})

    def test_prices_of_information(self):
        for r in rows("cost"):
            self.assertEqual((r["region"], r["left"], r["right"]), ("OPEN_INTERVAL", "0/1", "INF"))
            selected = [s for s in rows("frontier") if s["mode"] == r["mode"] and s["goal"] == r["goal"]]
            self.assertEqual(len({s["min_prices"] for s in selected}), 1)
            base = next(s for s in selected if s["d"] == "0")
            for key in ("count", "intersection", "first"):
                self.assertEqual(r[key], base[key])
            self.assertEqual(r["optimal_cost"], base["min_prices"]+"+0x")
            self.assertEqual(F(r["sample_premium"]), 10 if r["mode"] == "OPEN" else 9)

    def test_ties_and_strict_zero(self):
        # Четыре цены по 1, два права по 2. При x = 2 касаются три прямые
        keys = {f"P:{i}": Key(str(i), 1, 0, 1) for i in range(4)}
        keys.update({f"D:{i}": Key(str(i), 2, 0, 2) for i in range(2)})
        problem = Problem("BAND20", keys, {"J": Form(-3, 5, dict.fromkeys(keys, 1))})
        self.assertEqual(problem.minimum({"P:0", "P:1", "P:2"}, "J")[0], 0)
        front = solve(problem)
        self.assertEqual({d: p for d, (p, _) in front.best.items()}, {0: 4, 1: 2, 2: 0})
        self.assertEqual(breaks(front), {F(2)})
        self.assertEqual([r[0] for r in regions([front])], ["OPEN_INTERVAL", "POINT", "OPEN_INTERVAL"])
        self.assertEqual(cheapest(front, F(1))[1], (2,))
        price, ds, options = cheapest(front, F(2))
        self.assertEqual((price, ds, len(options)), (4, (0, 1, 2), 14))
        self.assertEqual(cheapest(front, F(3))[1], (0,))

    def test_incompatible_and_impossible(self):
        keys = {"P:a": Key("a", 3, 0, 2), "D:a": Key("a", 2, 0, 2)}
        claims = {"J": Form(-1, 1, {"P:a": 0, "D:a": 1})}
        self.assertEqual(solve(Problem("BAND20", keys, claims)).status, "INCOMPATIBLE")
        front = solve(Problem("OPEN", keys, claims))
        self.assertNotIn(0, front.best)
        self.assertEqual(front.best[1], (0, [("D:a",)]))
        zero = {"J": Form(-2, 0, {"P:a": 0, "D:a": 1})}
        self.assertEqual(solve(Problem("OPEN", keys, zero)).status, "IMPOSSIBLE")

    def test_output(self):
        info = json.loads((OUT/"result.json").read_text())
        self.assertEqual((info["scope"], info["transition"], info["actual_credit"]), (SCOPE, "STOP", "UNKNOWN"))
        self.assertEqual(info["rows"], dict(frontier=32, unit=4, margins=25, drop=96,
                                            counts=92, cost=4, losses=58))
        for table, size in info["rows"].items():
            data = rows(table)
            self.assertEqual(len(data), size)
            self.assertTrue(all(r["scope"] == SCOPE for r in data))
        ElementTree.parse(OUT/"prices.svg")
        for line in (OUT/"sha256.txt").read_text().splitlines():
            digest, file = line.split()
            self.assertEqual(hashlib.sha256((OUT/file).read_bytes()).hexdigest(), digest)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        OUT = Path(sys.argv.pop(1))
    unittest.main(verbosity=2)
