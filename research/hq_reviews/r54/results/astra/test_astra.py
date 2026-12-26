"""Авторские проверки без обращения к другим расчетам и данным"""

import csv
import json
import sys
import unittest
from collections import Counter
from hashlib import sha256
from itertools import combinations
from math import comb
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from source import FE, METHODS, MODELS, PAIRS, SCOPE, prepare, read_inputs
from space import LEAD, masks, rank, spread_failures

ROOT = HERE.parents[4]
OUT = HERE / "output"
N = 19
FULL = (1 << N) - 1


def direct(tables, model, method, mask, policy):
    """Деньги и позиции по строкам пакета, без аффинных коэффициентов"""
    ids = {r["security_id"]: int(r["available_tick"]) for r in tables["versions"]
           if r["version"] == "2"}
    quotes = {(r["security_id"], r["version"]): int(r["cents"]) for r in tables["versions"]}
    rates = {r["security_id"]: int(r["rate_micro"]) for r in tables["events"]}
    balance, = (r for r in tables["cash"] if r["model"] == model)
    cash = int(balance["cash_micro"])
    spent = pending = value = rights = 0
    for row in tables["packets"]:
        if row["model"] != model:
            continue
        key = row["security_id"]
        held, change = int(row["held"]), int(row["change"])
        rights += held * rates[key]
        if held == change == 0:
            continue
        mark = quotes[key, "2" if (mask >> (ids[key] - 1)) & 1 else "1"]
        price = mark if method == "RESTATED" else quotes[key, "1"]
        if change > 0 and price <= int(row["limit_cents"]):
            spent += change * price * 10003
            held += change
        if change < 0 and price >= int(row["limit_cents"]):
            pending -= change * price * 9997
            held += change
        assert held >= 0
        value += held * mark * 10000
    assert spent <= int(balance["reserve_micro"]) <= cash
    for r in tables["old"]:
        if r["model"] == model:
            if r["security_id"] == FE and policy == "PLAN_CLOSE":
                cash += int(r["amount_micro"])
            else:
                rights += int(r["amount_micro"])
    return cash - spent + pending + rights + value


class TestAstra(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables = read_inputs(ROOT)
        cls.ids, cls.forms, _ = prepare(cls.tables)
        cls.rows = {}
        for file in OUT.glob("*.csv"):
            with file.open(encoding="utf-8") as f:
                cls.rows[file.stem] = list(csv.DictReader(f))

    def test_hashes_scope_and_status(self):
        names = set()
        for line in (OUT / "sha256.txt").read_text().splitlines():
            digest, name = line.split()
            self.assertEqual(sha256((OUT / name).read_bytes()).hexdigest(), digest)
            names.add(name)
        self.assertEqual(names, {p.name for p in OUT.iterdir()} - {"sha256.txt"})
        for rows in self.rows.values():
            self.assertTrue(rows and all(r["scope"] == SCOPE for r in rows))
        summary = json.loads((OUT / "summary.json").read_text())
        self.assertEqual(summary["status"]["strict"], "STOP")
        self.assertEqual(summary["status"]["market_price"], "UNKNOWN")
        self.assertEqual(summary["scope"], SCOPE)
        self.assertIn(SCOPE, "".join(ElementTree.parse(OUT / "limits.svg").getroot().itertext()))

    def test_input_pin_and_publication_order(self):
        with patch.object(Path, "read_bytes", autospec=True, side_effect=self.missing_prices):
            with self.assertRaisesRegex(ValueError, "versions.csv"):
                read_inputs(ROOT)
        read = Path.read_bytes
        with patch.object(Path, "read_bytes", lambda p: b"" if p.name == "events.csv" else read(p)):
            with self.assertRaisesRegex(ValueError, "events.csv"):
                read_inputs(ROOT)
        reversed_rows = dict(self.tables, versions=self.tables["versions"][::-1])
        self.assertEqual(prepare(reversed_rows)[1], self.forms)

    @staticmethod
    def missing_prices(path):
        if path.name == "versions.csv":
            raise FileNotFoundError
        with path.open("rb") as stream:
            return stream.read()

    def test_exported_forms(self):
        for table, field, keys in [("affine", "model", MODELS), ("pair_affine", "pair", PAIRS)]:
            for m in METHODS:
                for key in keys:
                    rows = [r for r in self.rows[table] if r["method"] == m and r[field] == key]
                    f = self.forms[m, key]
                    self.assertEqual([r["security_id"] for r in rows], list(self.ids))
                    self.assertEqual({int(r["base_micro"]) for r in rows}, {f.base})
                    self.assertEqual(tuple(int(r["delta_micro"]) for r in rows), f.delta)
        for r in self.rows["base"]:
            self.assertEqual(int(r["base_micro"]), direct(self.tables, r["model"], "LOCKED", 0, r["policy"]))

    def test_direct_account_and_both_fe_policies(self):
        samples = {int(r["mask"]) for table in ("prefix", "witnesses") for r in self.rows[table]}
        for table in ("bounds", "prefix_bounds"):
            for r in self.rows[table]:
                samples.update([int(r["min_mask"]), int(r["max_mask"])])
        self.assertTrue({0, FULL, 8705, 140815, *(1 << i for i in range(N))} <= samples)
        for mask in samples:
            for method in METHODS:
                for model in MODELS:
                    for policy in ("KEEP", "PLAN_CLOSE"):
                        self.assertEqual(direct(self.tables, model, method, mask, policy),
                                         self.forms[method, model].value(mask))
        for table in ("prefix", "witnesses"):
            for r in self.rows[table]:
                h, b, m = (int(r[s + "_micro"]) for s in MODELS)
                self.assertEqual((h, b, m), tuple(self.forms[r["method"], s].value(int(r["mask"])) for s in MODELS))
                self.assertEqual(r["order"], rank(h, b, m))
                self.assertEqual((b - h, h - m, b - m),
                                 tuple(int(r[p.replace("-", "") + "_micro"]) for p in PAIRS))

    def test_bounds_and_lexicographic_extrema(self):
        self.assertEqual(len(self.rows["bounds"]), 6 * (N + 1))
        for r in self.rows["bounds"]:
            f = self.forms[r["method"], r["pair"]]
            k = int(r["k"])
            for side, direction in (("min", 1), ("max", -1)):
                take = sorted(range(N), key=lambda i: direction * f.delta[i])[:k]
                self.assertEqual(int(r[side + "_mask"]), sum(1 << i for i in take))
                self.assertEqual(int(r[side + "_micro"]), f.base + sum(f.delta[i] for i in take))
            self.assertEqual(sum(int(r[s]) for s in ("negative", "zero", "positive")), comb(N, k))
            for s, compare in (("negative", -1), ("zero", 0), ("positive", 1)):
                if int(r[s]):
                    witness = int(r["first_" + s])
                    self.assertEqual(witness.bit_count(), k)
                    v = f.value(witness)
                    self.assertEqual((v > 0) - (v < 0), compare)
                else:
                    self.assertEqual(r["first_" + s], "")
            if r["pair"] != "H-M":
                self.assertGreater(int(r["min_micro"]), 0)
            elif r["method"] == "RESTATED":
                self.assertLess(int(r["max_micro"]), 0)

    def test_joint_orders_and_all_fixed_sets(self):
        # При B на первом месте единственная неопределенная разность - H-M в LOCKED
        f = self.forms["LOCKED", "H-M"]
        upper = f.base + sum(max(x, 0) for x in f.delta)
        self.assertEqual(upper, 32728338)
        total_changes = 0
        for k in range(N + 1):
            flips, certified = 0, 0
            for values in combinations(f.delta, k):
                gap = f.base + sum(values)
                if gap == 0:
                    self.fail("tie")
                flips += gap > 0
                certified += upper + sum(x for x in values if x < 0) < 0
            total_changes += flips
            possible = comb(N, k)
            changes = self.rows["changes"][k]
            self.assertEqual((int(changes["order_changes"]), int(changes["leader_changes"])), (flips, 0))
            expected = Counter({("B>M>H", "B>M>H"): possible - flips, ("B>H>M", "B>M>H"): flips})
            trans = [r for r in self.rows["transitions"] if int(r["k"]) == k]
            self.assertEqual(Counter({(r["locked_order"], r["restated_order"]): int(r["count"])
                                      for r in trans}), expected)
            for j, method in enumerate(METHODS):
                rows = [r for r in self.rows["orders"] if r["method"] == method and int(r["k"]) == k]
                self.assertEqual(len(rows), 13)
                for r in rows:
                    self.assertEqual(int(r["count"]), sum(n for key, n in expected.items() if key[j] == r["order"]))
            for r in self.rows["guarantee_counts"]:
                if int(r["k"]) == k:
                    want = certified if (r["method"], r["goal"]) == ("LOCKED", "order") else possible
                    self.assertEqual(int(r["sufficient"]), want)
            for r in self.rows["bounds"]:
                if int(r["k"]) == k:
                    positive = possible
                    if r["pair"] == "H-M":
                        positive = flips if r["method"] == "LOCKED" else 0
                    self.assertEqual(int(r["positive"]), positive)
                    self.assertEqual(int(r["zero"]), 0)
        self.assertEqual(total_changes, 1856)
        self.assertEqual(int(self.rows["changes"][3]["first_order_mask"]), 8705)

    def test_prefix_certificates(self):
        self.assertEqual(len(self.rows["prefix"]), 40)
        for r in self.rows["prefix"]:
            method, tick = r["method"], int(r["tick"])
            prefix = (1 << tick) - 1
            self.assertEqual(int(r["mask"]), prefix)
            self.assertEqual(r["order"], "B>M>H")
            self.assertEqual(r["leader_guaranteed"], "YES")
            counts = {s["order"]: int(s["count"]) for s in self.rows["completions"]
                      if s["tick"] == r["tick"] and s["method"] == method}
            self.assertEqual(sum(counts.values()), 1 << (N - tick))
            bad = [1856, 1728, 864, 432, 16][tick] if method == "LOCKED" and tick < 5 else 0
            self.assertEqual(counts.get("B>H>M", 0), bad)
            self.assertEqual(int(r["order_counterexamples"]), bad)
            self.assertEqual(r["order_guaranteed"], "NO" if bad else "YES")
            if bad:
                counter = int(r["order_first_counterexample"])
                self.assertEqual(prefix & counter, prefix)
                self.assertGreater(self.forms[method, "H-M"].value(counter), 0)
        for r in self.rows["prefix_bounds"]:
            f = self.forms[r["method"], r["pair"]]
            t = int(r["tick"])
            for side, func in (("min", min), ("max", max)):
                witness = int(r[side + "_mask"])
                self.assertEqual(witness % (1 << t), (1 << t) - 1)
                bound = f.base + sum(f.delta[:t]) + sum(func(x, 0) for x in f.delta[t:])
                self.assertEqual(bound, int(r[side + "_micro"]))
                self.assertEqual(f.value(witness), bound)

    def test_first_guarantees(self):
        for r in self.rows["guarantees"]:
            special = (r["method"], r["goal"]) == ("LOCKED", "order")
            self.assertEqual(tuple(int(r[k]) for k in ("prefix_tick", "min_fixed", "optimal_sets", "first_mask")),
                             (5, 1, 2, 256) if special else (0, 0, 1, 0))
        f = self.forms["LOCKED", "H-M"]
        best = f.base + sum(max(x, 0) for x in f.delta)
        self.assertEqual([i for i, x in enumerate(f.delta, 1) if best + min(x, 0) < 0], [9, 13])

    def test_ties_mask_order_and_propagation(self):
        self.assertEqual(rank(1, 1, 1), "B=H=M")
        self.assertEqual(LEAD[rank(2, 1, 2)], "H=M")
        self.assertEqual(list(masks(4, 2)), [3, 5, 9, 6, 10, 12])
        flags = bytearray([0, 0, 2, 0, 0, 4, 8, 0])
        spread_failures(flags, 3)
        self.assertEqual(list(flags), [14, 4, 10, 0, 12, 4, 8, 0])


if __name__ == "__main__":
    if len(sys.argv) > 1:
        OUT = Path(sys.argv.pop(1))
    unittest.main(verbosity=2)
