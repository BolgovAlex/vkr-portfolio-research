"""Авторские проверки из корня проекта, необязательный аргумент - каталог результата"""

import csv
import hashlib
import itertools
import json
import sys
import unittest
from collections import defaultdict
from decimal import Decimal as D
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from comparison import changes, classify, difference, evaluate, extremes, separate
from costs import cube, level_cost, read_inputs

OUT = HERE / "output"
METRICS = ("total", "depth", "mid_minus_10bp", "total_minus_mark")
PAIRS = ("B-H", "B-M", "H-M")
SMALL = ("CUSIP.00206R102", "CUSIP.337932107", "CUSIP.580135101", "CUSIP.713448108")


def oracle(tables):
    """Отдельный расчет в USD через оборот заявки и подписанное количество"""
    tickets = {(r["model"], r["security_id"]): D(r["mark_usd"]) for r in tables["tickets.csv"]}
    orders = {(r["model"], r["security_id"]): int(r["change"]) for r in tables["packets.csv"]}
    best = {(r["case"], r["security_id"]): (D(r["bid_cents"]) / 100, D(r["ask_cents"]) / 100)
            for r in tables["depth.csv"] if r["level"] == "1"}
    fills = defaultdict(list)
    for r in tables["slices.csv"]:
        fills[r["case"], r["model"], r["security_id"]].append(
            (int(r["signed_qty"]), D(r["price_cents"]) / 100))
    results, full = {}, {}
    for (s, i), (bid, ask) in best.items():
        mid = (bid + ask) / 2
        for model in "BHM":
            key = s, model, i
            order = orders.get((model, i), 0)
            mark = tickets.get((model, i), D(0))
            qty = sum(q for q, _ in fills[key])
            signed = sum((q * p for q, p in fills[key]), D(0))
            total = signed - qty * mark + abs(signed) * D("0.0003")
            results[key] = (total, signed - qty * (ask if order > 0 else bid),
                            signed - qty * mid - abs(qty) * mid / 1000,
                            total - abs(order) * mark * D("0.0003"))
            full[key] = qty == order
    return results, full


def budget(d, pick):
    """Динамическая программа по точному числу замен, затем по бюджету до k"""
    exact = [D(0)]
    for row in d.values():
        candidates = defaultdict(list)
        for k, value in enumerate(exact):
            for s, amount in row.items():
                candidates[k + (s != "WALK")].append(value + amount)
        exact = [pick(candidates[k]) for k in range(len(exact) + 1)]
    return list(itertools.accumulate(exact, pick))


class Examples(unittest.TestCase):
    def test_loss_before_reversal_and_negative_start(self):
        for t in (1, -1):
            d = {"A": {"WALK": 2*t, "X": -t}, "B": {"WALK": t, "X": 0}}
            loss, reverse = changes(d)
            self.assertEqual((loss.count, loss.after, reverse.count, reverse.after), (1, 0, 2, -t))
            self.assertEqual(evaluate(d, loss.vector), 0)
            self.assertEqual(evaluate(d, reverse.vector), -t)

    def test_zero_and_impossible(self):
        self.assertEqual(changes({"A": {"WALK": 0, "X": 5}}), [])
        for v in (0, 1):
            loss, reverse = changes({"A": {"WALK": 2, "X": v}})
            self.assertEqual(loss.count, 1 if v == 0 else None)
            self.assertEqual((reverse.status, reverse.after), ("IMPOSSIBLE", v))
        self.assertEqual([classify(a, b) for a, b in
                          [(0, 0), (0, 1), (-1, 0), (1, 1), (-1, -1), (-1, 1)]],
                         ["ZERO", "NONNEGATIVE", "NONPOSITIVE", "POSITIVE", "NEGATIVE", "BOTH"])

    def test_common_ladder_and_ties(self):
        x = {"A": {"WALK": 3, "X": 10}}
        y = {"A": {"WALK": 2, "X": 9}}
        self.assertEqual(list(separate(x, y, "SHARED")), [(-6, 1), (8, 1)])
        self.assertEqual(changes(difference(x, y))[0].status, "IMPOSSIBLE")
        self.assertEqual(list(separate(x, {"A": {"WALK": 1, "X": 1}}, "SHARED")),
                         [(2, 0), (9, 0)])

    def test_half_cent_and_direction(self):
        self.assertEqual(level_cost(1, 101, 100, 101, 201), (10303, 0, 3995))
        self.assertEqual(level_cost(-1, 100, 101, 100, 201), (10300, 0, 3995))
        self.assertEqual(level_cost(0, 100, 101, 100, 201), (0, 0, 0))


class Pinned(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg, cls.raw = read_inputs(Path.cwd())
        cls.cases = cls.cfg["cases"]
        cls.ids = sorted(r["security_id"] for r in cls.raw["conditions.csv"])
        cls.values, cls.full = oracle(cls.raw)
        cls.files = {}
        for file in OUT.glob("*.csv"):
            with file.open(encoding="utf-8", newline="") as stream:
                cls.files[file.stem] = list(csv.DictReader(stream))
        cls.vectors = defaultdict(dict)
        for r in cls.files["vectors"]:
            cls.vectors[r["vector_id"]][r["security_id"]] = r["case"]

    def book(self, model, metric):
        k = METRICS.index(metric)
        return {i: {s: self.values[s, model, i][k] for s in self.cases} for i in self.ids}

    def delta(self, pair, metric):
        return difference(*(self.book(m, metric) for m in pair.split("-")))

    def test_files_and_coverage(self):
        for line in (OUT / "sha256.txt").read_text().splitlines():
            digest, file = line.split()
            self.assertEqual(hashlib.sha256((OUT / file).read_bytes()).hexdigest(), digest)
        status = json.loads((OUT / "result.json").read_text())
        self.assertEqual((status["transition"], status["submission"], status["event_coverage"]),
                         ("STOP", "STOP", "UNKNOWN"))
        self.assertEqual(status["shared"], 7**19)
        self.assertEqual(status["rows"], {k: len(v) for k, v in self.files.items()})
        for rows in self.files.values():
            self.assertTrue(all(r["scope"] == "SYNTHETIC_ONLY" for r in rows))
        for name, field, choices in [("bounds", "space", ["UNIFORM", "SHARED"]),
                                     ("independent", "space", ["UNIFORM", "SHARED"]),
                                     ("walk", "goal", ["LOSS", "REVERSAL"])]:
            self.assertCountEqual([(r["pair"], r["metric"], r[field]) for r in self.files[name]],
                                  itertools.product(PAIRS, METRICS, choices))
        self.assertCountEqual([(r["case"], r["model"]) for r in self.files["by_case"]],
                              itertools.product(self.cases, "BHM"))
        self.assertEqual(len(self.files["vectors"]), 19 * len(self.vectors))
        used = {r[k] for r in self.files["bounds"] for k in ("min_vector", "max_vector")}
        self.assertEqual(set(self.vectors), used | {r["vector_id"] for r in self.files["walk"]})
        for v in self.vectors.values():
            self.assertEqual(sorted(v), self.ids)
            self.assertTrue(set(v.values()) <= set(self.cases))

    def test_missing_duplicate_and_bad_reference(self):
        rows = self.raw["slices.csv"]
        empty = next(r for r in rows if r["signed_qty"] == "0")
        for bad in ([r for r in rows if r != empty], rows + [empty]):
            with self.assertRaises(ValueError):
                cube(self.cfg, {**self.raw, "slices.csv": bad})
        mark = [dict(r, fees_usd="0") if r["case"] == "MARK" else r
                for r in self.raw["portfolios.csv"]]
        with self.assertRaisesRegex(ValueError, "MARK"):
            cube(self.cfg, {**self.raw, "portfolios.csv": mark})

    def test_costs_and_exact_zero(self):
        ids, computed = cube(self.cfg, self.raw)
        self.assertEqual(ids, self.ids)
        self.assertEqual(len(computed), 399)
        for key, amounts in self.values.items():
            self.assertEqual(tuple(D(n) / 1_000_000 for n in computed[key]), amounts)
        for r in self.files["by_case"]:
            for k, metric in enumerate(METRICS):
                expected = sum(self.values[r["case"], r["model"], i][k] for i in self.ids)
                self.assertEqual(D(r[metric + "_usd"]), expected)
            if r["case"] == "DENSE":
                self.assertEqual(D(r["depth_usd"]), 0)

    def test_endpoints_and_independent(self):
        for name in ("bounds", "independent"):
            for r in self.files[name]:
                x, y = (self.book(m, r["metric"]) for m in r["pair"].split("-"))
                d = difference(x, y)
                uniform = r["space"] == "UNIFORM"

                def end(book, pick):
                    if uniform:
                        return pick(sum(row[s] for row in book.values()) for s in self.cases)
                    return budget(book, pick)[-1]

                for field, pick, other in [("min", min, max), ("max", max, min)]:
                    result = D(r[field + "_usd"])
                    if name == "bounds":
                        v = self.vectors[r[field + "_vector"]]
                        if uniform:
                            self.assertEqual(len(set(v.values())), 1)
                        self.assertEqual(evaluate(d, v), result)
                        self.assertEqual(result, end(d, pick))
                    else:
                        self.assertEqual(result, end(x, pick) - end(y, other))
                        gap = "lower" if pick is min else "upper"
                        self.assertEqual(D(r[gap + "_gap_usd"]), abs(result - end(d, pick)))
                self.assertEqual(r["sign"], classify(D(r["min_usd"]), D(r["max_usd"])))

    def test_walk_all_budgets(self):
        for r in self.files["walk"]:
            d = self.delta(r["pair"], r["metric"])
            path = budget(d, min)
            self.assertEqual(path[0], D(r["walk_usd"]))
            self.assertGreater(path[0], 0)
            k = next(k for k, x in enumerate(path) if x < 0 or (r["goal"] == "LOSS" and x == 0))
            self.assertEqual((r["status"], int(r["min_changes"])), ("ATTAINED", k))
            v = self.vectors[r["vector_id"]]
            self.assertEqual(sum(s != "WALK" for s in v.values()), k)
            self.assertEqual((D(r["best_before_usd"]), D(r["witness_usd"])), (path[k-1], path[k]))
            self.assertEqual(evaluate(d, v), path[k])

    def test_enumerate_four_securities(self):
        d = self.delta("H-M", "mid_minus_10bp")
        fixed = sum(row["WALK"] for i, row in d.items() if i not in SMALL)
        small = {i: d[i] for i in SMALL}
        all_values = []
        for v in itertools.product(self.cases, repeat=4):
            value = fixed + sum(d[i][s] for i, s in zip(SMALL, v, strict=True))
            all_values.append((sum(s != "WALK" for s in v), value))
        self.assertEqual(len(all_values), 2401)
        _, (low, _), (high, _) = list(extremes(small))[1]
        self.assertEqual((low + fixed, high + fixed),
                         (min(x for _, x in all_values), max(x for _, x in all_values)))
        for k, value in enumerate(budget(small, min)):
            self.assertEqual(value + fixed, min(x for n, x in all_values if n <= k))
        self.assertEqual(min(k for k, x in all_values if x <= 0), 4)
        self.assertEqual(min(k for k, x in all_values if x < 0), 4)

    def test_full_execution_condition(self):
        d = self.delta("H-M", "mid_minus_10bp")
        feasible = {i: {s: x for s, x in row.items() if all(self.full[s, m, i] for m in "HM")}
                    for i, row in d.items()}
        v = dict.fromkeys(self.ids, "DENSE")
        for code in ("26441C204", "29364G103", "580135101", "931142103"):
            v["CUSIP." + code] = "WALK"
        for code in ("704326107", "713448108"):
            v["CUSIP." + code] = "LAG"
        self.assertEqual(evaluate(feasible, v), D("1.494160"))
        self.assertEqual(budget(feasible, min)[-1], D("1.494160"))


if __name__ == "__main__":
    if len(sys.argv) > 1:
        OUT = Path(sys.argv.pop(1))
    unittest.main(verbosity=2)
