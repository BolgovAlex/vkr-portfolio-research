"""Статическая проверка формул на целочисленной сетке и разрешенных строках."""

from collections import Counter
import csv
from fractions import Fraction as Q
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import geometry as geo
import inputs
import run
import study

ROOT = Path(__file__).resolve().parents[5]


def direct(values, x):
    # В проверке все оценки кратны одной миллионной цента
    errors = {name:abs(1_000_000*x-price) for name, price in values.items()}
    distance = min(errors.values())
    return tuple(sorted(name for name, value in errors.items() if value == distance))


def scaled(estimates):
    return {name:int(value * 1_000_000) for name, value in estimates.items()}


def truth_table(estimates):
    # Правее наибольшей оценки ближе всего она сама при любом дальнейшем росте x
    values = scaled(estimates)
    return {x:direct(values, x) for x in range(1, max(values.values())//1_000_000+3)}


def oracle_shifts(estimates, lookup, c):
    previous = set(lookup[c])
    answers = {k:[] for k in ("CHANGE","TIE","MIDPOINT","SHARE","STRICT","NEW_SOLE")}
    for x, names in lookup.items():
        new = set(names)
        if previous != new:
            answers["CHANGE"].append(x)
        if len(new) > 1:
            answers["TIE"].append(x)
        if len({estimates[m] for m in names}) > 1:
            answers["MIDPOINT"].append(x)
        if previous & new and new - previous:
            answers["SHARE"].append(x)
        if not new & previous:
            answers["STRICT"].append(x)
            if len(new) == 1:
                answers["NEW_SOLE"].append(x)
    for name, points in answers.items():
        minimum = min((abs(p-c) for p in points), default=None)
        answers[name] = [(p, lookup[p]) for p in points if abs(p-c) == minimum]
    return answers


class Lattice(unittest.TestCase):
    def grid(self, values):
        return geo.partition(geo.cells(values))

    def test_equal_forecasts_never_separate(self):
        values = {"PREV":Q(10), "PEERS":Q(10)}
        regions = self.grid(values)
        self.assertEqual(len(regions), 1)
        self.assertEqual(geo.winners(regions, 10**30), ("PEERS","PREV"))
        old, moves = geo.sensitivity(regions, 1)
        self.assertEqual(moves["TIE"], (geo.Hit(1, old),))
        for kind in ("CHANGE","STRICT","SHARE","MIDPOINT","NEW_SOLE"):
            self.assertEqual(moves[kind], ())
        fake = inputs.Case(("Y","S","D","A"), "UNKNOWN", 10, values)
        row = next(study.pairs(fake))
        self.assertEqual((row["a_state"],row["tie_state"],row["b_state"]),
                         ("EMPTY","UNBOUNDED","EMPTY"))

    def test_between_cents_by_half_millionth(self):
        r = self.grid({"PEERS":Q("1.999999"), "PREV":4})
        self.assertEqual(geo.winners(r, 2), ("PEERS",))
        self.assertEqual(geo.winners(r, 3), ("PREV",))
        self.assertFalse(geo.sensitivity(r, 3)[1]["TIE"])
        other = self.grid({"PEERS":Q("2.000001"),"PREV":4})
        self.assertEqual(geo.winners(other, 3), ("PEERS",))

    def test_integer_tie_vs_strict(self):
        r = self.grid({"PREV":5, "MED5":7})
        old, answers = geo.sensitivity(r, 5)
        self.assertEqual(old, ("PREV",))
        self.assertEqual(answers["CHANGE"], (geo.Hit(6,("MED5","PREV")),))
        self.assertEqual(answers["TIE"], answers["CHANGE"])
        self.assertEqual(answers["STRICT"], (geo.Hit(7,("MED5",)),))
        _, from_tie = geo.sensitivity(r, 6)
        self.assertEqual([x.cent for x in from_tie["CHANGE"]], [5,7])
        self.assertFalse(from_tie["STRICT"])

    def test_empty_positive_domain_and_skipped_middle(self):
        cat = geo.cells({"MEAN5":Q("0.1"), "PREV":Q("0.2")})
        self.assertEqual([row.state for row in cat], ["EMPTY","EMPTY","UNBOUNDED"])
        self.assertEqual(geo.winners(geo.partition(cat), 1), ("PREV",))
        cat = geo.cells({"PREV":2,"MED5":Q("2.2"),"PEERS":Q("2.4")})
        self.assertEqual(cat[2].state, "EMPTY")
        self.assertEqual(geo.winners(geo.partition(cat), 3), ("PEERS",))

    def test_three_way_boundary_and_no_arbitrary_direction(self):
        reg = self.grid({"PEERS":2, "PREV":4, "MED5":4, "MEAN5":6})
        self.assertEqual(geo.winners(reg, 3), ("MED5","PEERS","PREV"))
        old, shifts = geo.sensitivity(reg, 4)
        self.assertEqual(old, ("MED5","PREV"))
        self.assertEqual([p.cent for p in shifts["TIE"]], [4])
        self.assertEqual([p.cent for p in shifts["MIDPOINT"]], [3,5])
        self.assertEqual([p.cent for p in shifts["SHARE"]], [3,5])
        self.assertEqual([p.cent for p in shifts["STRICT"]], [2,6])

    def test_all_small_configurations(self):
        for values in product(map(Q, ("0.1","1.1","2.9","4.1")), repeat=4):
            est = dict(zip(geo.METHODS, values))
            reg, lookup = self.grid(est), truth_table(est)
            for x, best in lookup.items():
                self.assertEqual(geo.winners(reg, x), best)
                expected = oracle_shifts(est, lookup, x)
                actual = {name:[(h.cent,h.winners) for h in hits]
                          for name,hits in geo.sensitivity(reg,x)[1].items()}
                self.assertEqual(actual, expected)

    def test_no_candidate_or_inexact_input(self):
        for bad in ({}, {"CANDIDATE":1}, {"PREV":0}, {"PREV":-1}, {"PEERS":1.1}):
            with self.assertRaises(ValueError):
                geo.cells(bad)
        for x in (0,-1,True,Q("1.1")):
            with self.assertRaises(ValueError):
                geo.winners(self.grid({"MED5":2}), x)


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = inputs.load(ROOT)
        cls.tables, cls.stats = study.analyze(cls.cases)

    def test_missing_five_observations(self):
        reduced = [x for x in self.cases if len(x.estimates) < 4]
        self.assertEqual([x.key[2] for x in reduced], ["2019-11-06","2021-12-02"])
        for c in reduced:
            self.assertEqual(set(c.estimates), {"PEERS","PREV"})
            res = study.evaluate(c)
            self.assertEqual(len(res["pairs"]), 1)
            self.assertEqual(sum(r["reason"] == "NO_FIVE_PRICES" for r in res["methods"]), 2)
            self.assertTrue(all(set(r["winners"].split("|")) <= set(c.estimates) for r in res["regions"]))

    def test_full_partitions_and_minimal_distances_by_direct_integer_errors(self):
        for case in self.cases:
            est, c = case.estimates, case.candidate
            reg = geo.partition(geo.cells(est))
            observed = study.evaluate(case)
            expected = truth_table(est)
            expected[c] = direct(scaled(est), c)
            for x, names in expected.items():
                self.assertEqual(geo.winners(reg, x), names)
            self.assertEqual(geo.winners(reg, 10**25), direct(scaled(est), 10**25))
            for kind, targets in oracle_shifts(est, expected, c).items():
                rows = [r for r in observed["shifts"] if r["scope"]=="ALL" and r["criterion"]==kind]
                hits = [(r["target_cent"], tuple(r["target_winners"].split("|"))) for r in rows
                        if r["status"]=="OK"]
                self.assertEqual(hits, targets)
                if targets:
                    d = abs(targets[0][0]-c)
                    self.assertEqual(observed["sensitivity"][0][kind.lower()+"_pct"], Q(100*d,c))
                else:
                    self.assertEqual(rows[0]["status"],"EMPTY")

    def test_all_pair_domains_by_independent_inequalities(self):
        records = self.tables["pairs"]
        self.assertEqual(len(records), 110)
        self.assertEqual(Counter(r["tie_state"] for r in records),
                         {"EMPTY":94,"FINITE":12,"UNBOUNDED":4})
        for row in records:
            a = int(row["a_cents"]*10**6)
            b = int(row["b_cents"]*10**6)
            grid = {1, 10**20}
            for prefix in ("a","b","tie"):
                for suffix in ("_first_cent","_last_cent"):
                    p = row[prefix+suffix]
                    if p is not None:
                        grid.update(x for x in (p-1,p,p+1) if x>0)
            for x in grid:
                covered = [p for p in ("a","b","tie") if row[p+"_state"]!="EMPTY"
                           and row[p+"_first_cent"]<=x
                           and (row[p+"_last_cent"] is None or x<=row[p+"_last_cent"])]
                da, db = abs(10**6*x-a), abs(10**6*x-b)
                self.assertEqual(covered, ["a" if da<db else "b" if da>db else "tie"])

    def test_current_leader_tie_and_a_tie_of_other_methods(self):
        sensitivity = {(r["date"],r["security_id"]):r for r in self.tables["sensitivity"]}
        first = sensitivity["2019-02-13","CUSIP.29364G103"]
        self.assertEqual((first["change_cents"], first["share_cents"], first["strict_cents"]),
                         (115,115,116))
        displaced = sensitivity["2021-04-30","CUSIP.756109104"]
        self.assertEqual((displaced["tie_cents"],displaced["strict_cents"],displaced["new_sole_cents"]),
                         (6,6,24))
        self.assertIsNone(displaced["share_cents"])
        self.assertIsNone(displaced["midpoint_cents"])
        self.assertEqual(sensitivity["2019-03-15","CUSIP.233331107"]["change_cents"], 1)

    def test_candidate_cannot_move_boundaries(self):
        for case in self.cases:
            changed = inputs.Case(case.key, case.status, 1, case.estimates)
            a, b = study.evaluate(case), study.evaluate(changed)
            self.assertEqual(a["regions"], b["regions"])
            self.assertEqual(a["cells"], b["cells"])
            for p, q in zip(a["pairs"], b["pairs"], strict=True):
                for field in set(p)-{"candidate_cents","winners"}:
                    self.assertEqual(p[field], q[field])

    def test_all_original_keys_and_omissions(self):
        self.assertEqual((len(self.cases), len(self.tables["omissions"])), (20,58))
        self.assertEqual(self.stats["ALL"]["closest"], {"MEAN5":10,"PREV":5,"PEERS":3,"MED5":2})
        for row in self.tables["omissions"]:
            index = 2 if row["omitted"]=="DATE" else 3
            retained = [c for c in self.cases if row["scope"] in ("ALL", c.status)
                        and c.key[index] != row["block"]]
            self.assertEqual(row["n"],len(retained))
            differences = [(abs(c.candidate-c.estimates["PREV"])-abs(c.candidate-c.estimates["PEERS"]))
                           /c.candidate for c in retained]
            self.assertEqual(row["gain_bp"],10000*sum(differences)/len(retained))
            self.assertEqual(row["wins"],sum(d>0 for d in differences))
            if row["omitted"]=="DATE" and row["block"]=="2021-12-09":
                self.assertEqual(row["removed"],2)
        changed = [(r["scope"],r["block"]) for r in self.tables["omissions"] if r["changed"]]
        self.assertCountEqual(changed,[("CASH_ONLY","2021-12-02"),("CASH_ONLY","CUSIP.713448108")])

    def test_bad_record_and_absent_manifest(self):
        record = inputs.rows(ROOT / inputs.ROOT / "r86/acceptance/output/priority.csv")[0]
        for field in ("mean5_cents","prev_cents","peers_cents","candidate_cents","price_status"):
            with self.assertRaises(inputs.Stop):
                inputs.parse(record | {field:""})
        with TemporaryDirectory() as folder:
            root = Path(folder)
            out = root / "out"
            self.assertEqual(run.build(root, out),"STOP")
            self.assertEqual(json.loads((out/"summary.json").read_text())["independent_close"],"UNKNOWN")
            self.assertFalse((out/"regions.csv").exists())

    def test_output_format_and_keys(self):
        with TemporaryDirectory() as folder:
            out = Path(folder) / "out"
            self.assertEqual(run.build(ROOT,out), "OK")
            for name, suffix in (("regions",("first_cent",)),("pairs",("method_a","method_b")),
                                 ("sensitivity",()), ("cells",("sequence",)), ("methods",("method",)),
                                 ("shifts",("scope","criterion","target_cent")),("comparison",("scope",)),
                                 ("omissions",("scope",))):
                data = (out/(name+".csv")).read_bytes()
                self.assertFalse(data.startswith(b"\xef\xbb\xbf") or b"\r" in data)
                records = list(csv.DictReader(data.decode().splitlines()))
                self.assertEqual(tuple(records[0])[:4], inputs.KEY)
                keys = [tuple(int(r[k]) if r[k] and k in ("first_cent","sequence","target_cent") else r[k]
                              for k in inputs.KEY+suffix) for r in records]
                self.assertEqual(keys,sorted(set(keys)))
            with self.assertRaises(FileExistsError):
                run.build(ROOT,out)
