"""Проверки определения потери, области порядков и опубликованных векторов"""

import csv
import json
import re
import sys
import tempfile
import unittest
from collections import Counter, defaultdict
from fractions import Fraction as Q
from itertools import product
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
SHARED = ROOT / "research/hq_reviews/r89/shared"
sys.path.insert(0, str(HERE))

from orders import bound_dates, differences, placements
from pairs89 import (KEY, brier, credit, date_key, evaluate, inventory, load,
                     pair_key, probability, projection, winner)
from run import run
from summary89 import daily_scores, summaries, summarize


def average(values):
    return sum(values) / len(values)


def exactly_one(rows, **fields):
    value, = (r for r in rows if all(r[k] == v for k, v in fields.items()))
    return value


class Loss(unittest.TestCase):
    def test_tie_is_expected_score(self):
        for p in (Q(), Q(1, 2), Q(3, 5), Q(1)):
            self.assertEqual(brier(p, "TIE"), Q(1, 4)+(p-Q(1, 2))**2)
            self.assertEqual(credit(p, "TIE"), Q(1, 2))
        self.assertEqual(credit(Q(1, 2), "I"), Q(1, 2))
        self.assertEqual(credit(Q(1, 2), "J"), Q(1, 2))
        self.assertEqual(brier(Q(1, 2), "TIE"), Q(1, 4))

    def test_swap(self):
        for n in range(121):
            for result, reverse in (("I", "J"), ("J", "I"), ("TIE", "TIE")):
                p = Q(n, 120)
                self.assertEqual(brier(p, result), brier(1-p, reverse))
                self.assertEqual(credit(p, result), credit(1-p, reverse))

    def test_integer_identity_all_probabilities(self):
        for result in ("I", "J", "TIE"):
            losses = [brier(Q(n, 120), result)*14400 for n in range(121)]
            for h, b in product(range(121), repeat=2):
                d = differences(dict(h_numerator=h, b_numerator=b))[result]
                self.assertEqual(d, losses[b]-losses[h])
                if result == "TIE":
                    self.assertEqual(d < 0, abs(b-60) < abs(h-60))
                else:
                    self.assertEqual(d < 0, b > h if result == "I" else b < h)

    def test_rounding_does_not_make_tie(self):
        small = Q(1, 10**20)
        self.assertEqual(format(small, ".12f"), format(Q(), ".12f"))
        self.assertEqual(winner(small, Q()), "I")

    def test_scenario_count(self):
        example = dict(zip(KEY, ("2019", "2018-12-31", 1, 2, "X", "Y")),
                       h_wins="27", h_ties="3", h_numerator="57")
        self.assertEqual(probability(example, "h"), Q(57, 120))
        for change in (dict(h_numerator="56"), dict(h_wins="59", h_numerator="121")):
            with self.assertRaisesRegex(ValueError, "STOP"):
                probability(example | change, "h")

    def test_absence_is_not_zero(self):
        empty = summarize([], [])
        self.assertEqual(empty["status"], "UNKNOWN")
        self.assertIsNone(empty["h_score"])
        self.assertIsNone(empty["delta"])


class Domain(unittest.TestCase):
    def test_endpoint_duplicates_and_tail(self):
        known = {1: Q(-1), 2: Q(0), 3: Q(0)}
        all_cases = list(placements(known, (4, 5)))
        self.assertEqual(len(all_cases), 4**2+4)
        self.assertTrue(all(min(case.values()) >= -1 for case in all_cases))
        self.assertIn({4: Q(-1), 5: Q(-1)}, all_cases)
        for test in (lambda v: -1 < v < 0, lambda v: v > 0):
            signs = {winner(c[4], c[5]) for c in all_cases if test(c[4]) and test(c[5])}
            self.assertEqual(signs, {"I", "J", "TIE"})

    def test_no_missing_or_out_of_scope(self):
        self.assertEqual(list(placements({1: Q(1)}, ())), [{}])
        with self.assertRaisesRegex(ValueError, "STOP"):
            list(placements({1: Q(1)}, (2, 3, 4)))

    def test_conflicting_inputs_stop(self):
        row = dict(zip(KEY, ("2021", "2021-03-31", 1, 2, "X", "Y")), y_i=Q(0), y_j=None)
        with self.assertRaisesRegex(ValueError, "STOP"):
            inventory([row, row | {"y_j": Q(0)}])
        row.update(entry="2021-04-01", exit="2021-05-03", sessions="22",
                   y_i="0", y_j="0", status="CONDITIONAL", winner="I")
        for change in ({}, {"y_i": "-2"}, {"status": "UNKNOWN"}):
            with self.assertRaisesRegex(ValueError, "STOP"):
                evaluate(row | change, Q(1, 2), Q(1, 2))


class Panel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.groups = load(SHARED)
        cls.days = daily_scores(cls.groups)
        cls.limits, cls.vectors, cls.conflicts = bound_dates(cls.groups)
        cls.metrics, cls.intervals, cls.omissions = summaries(cls.days, cls.limits)

    def test_coverage(self):
        rows = [r for g in self.groups.values() for r in g]
        self.assertEqual(len({pair_key(r) for r in rows}), 4320)
        self.assertEqual(Counter(x["reason"] for x in rows),
                         {"": 3752, "MISSING_Y_I": 123, "MISSING_Y_J": 83,
                          "MISSING_Y_IJ": 2, "NO_HORIZON": 360})
        self.assertEqual(sum(r["winner"] == "TIE" for r in rows), 0)
        for x in rows:
            if x["status"] != "CONDITIONAL":
                self.assertTrue(all(x[f] is None for f in ("h_score", "b_score", "delta", "h_credit", "b_credit")))
        self.assertEqual(len(self.limits), 33)
        self.assertEqual(Counter(r["cells"] for r in self.limits), {1: 21, 32: 10, 930: 2})

    def test_information_split(self):
        published = projection(SHARED / "forecasts.csv")
        self.assertFalse(any({"y_i", "y_j", "entry", "exit", "winner", "status"} & r.keys()
                             for r in published.values()))
        for rows in self.groups.values():
            for r in rows:
                for m in ("h", "b"):
                    self.assertEqual(r[m+"_numerator"], int(published[pair_key(r)][m+"_numerator"]))

    def test_weights_and_benchmark_decomposition(self):
        samples = [[r for r in g if r["winner"]] for g in self.groups.values() if g[0]["entry"]]
        for mode, batches in (("DATE", samples), ("COMPLETE", [s for s in samples if len(s) == 120]),
                              ("PAIR", [[r for s in samples for r in s]])):
            row = exactly_one(self.metrics, year="ALL", weighting=mode)
            for m in ("h", "b"):
                def terms(r):
                    return (Q(r[m+"_numerator"], 120)-Q(1, 2)) * (1 if r["winner"] == "I" else -1)
                alignment = average([average([terms(r) for r in batch]) for batch in batches])
                self.assertEqual(alignment, row[m+"_alignment"])
                self.assertEqual(row[m+"_gain"], alignment-row[m+"_spread2"])
                self.assertEqual(row[m+"_score"], Q(1, 4)-row[m+"_gain"])
            self.assertGreater(row["delta"], 0)
        main = exactly_one(self.metrics, year="ALL", weighting="DATE")
        self.assertEqual(main["delta"], Q(1159999, 432432000))
        self.assertTrue(main["b_score"] > main["h_score"] > Q(1, 4))

    def test_qualitative_robustness(self):
        self.assertEqual(len(self.omissions), 69)
        whole = [r for r in self.omissions if r["year"] == "ALL"]
        self.assertEqual(len(whole), 36)
        self.assertTrue(all(r["lower"] > 0 and r["delta"] > 0 for r in whole))
        changes = {r["signal"] for r in self.omissions if r["delta"] < 0}
        self.assertEqual(changes, {"2020-12-31", "2021-06-30"})
        replacement = exactly_one(whole, replacement=1)
        self.assertEqual(replacement["signal"], "2021-08-31")
        self.assertGreater(replacement["change"], 0)
        self.assertEqual(replacement["pairs"], 3632)
        for r in whole:
            kept = [d for d in self.days if not d["no_horizon"] and
                    (d["year"] != r["removed_year"] or (r["signal"] and d["signal"] != r["signal"]))]
            self.assertEqual(average([d["delta"] for d in kept]), r["delta"])

    def test_independent_lattice(self):
        # Иная сетка дает оба порядка и равенство внутри каждого интервала
        for d in self.limits:
            if d["unknown"] == 0:
                self.assertEqual(d["lower"], d["upper"])
                continue
            group = self.groups[date_key(d)]
            values = {i: y for i, (_, y) in inventory(group).items()}
            missing = [i for i, y in values.items() if y is None]
            knots = sorted({Q(-1)} | {v for v in values.values() if v is not None})
            grid = knots + [knots[-1]+Q(1, 2), knots[-1]+7]
            for a, b in zip(knots, knots[1:]):
                grid += [(3*a+b)/4, (a+3*b)/4]
            fixed = sum(r["delta"] for r in group if r["winner"])
            free = []
            for r in group:
                if r["winner"]:
                    continue
                h, b = Q(r["h_numerator"], 120), Q(r["b_numerator"], 120)
                i_wins, j_wins = (1-b)**2-(1-h)**2, b*b-h*h
                free.append((r["i"], r["j"], (j_wins, (i_wins+j_wins)/2, i_wins)))
            totals = set()
            for xs in product(grid, repeat=len(missing)):
                values.update(zip(missing, xs))
                totals.add(fixed + sum(loss[(values[i] > values[j])-(values[i] < values[j])+1]
                                       for i, j, loss in free))
            self.assertEqual((min(totals)/120, max(totals)/120), (d["lower"], d["upper"]))
            self.assertEqual((fixed+sum(min(z) for _, _, z in free))/120, d["relaxed_lower"])
            self.assertEqual((fixed+sum(max(z) for _, _, z in free))/120, d["relaxed_upper"])

    def test_achievable_endpoints_and_incompatible_preferences(self):
        total = exactly_one(self.intervals, year="ALL")
        self.assertEqual((total["lower"], total["upper"]), (Q(34213, 28512000), Q(129493, 28512000)))
        self.assertEqual((total["h_certain"], total["b_certain"], total["unresolved"]), (18, 12, 3))
        self.assertTrue(all(r["lower"] > 0 for r in self.intervals))
        self.assertEqual([r["year"] for r in self.intervals if r["relaxed_lower"] < 0], ["2019", "2021"])
        for c in self.conflicts:
            self.assertGreaterEqual(Q(c["must_exceed_y"]), Q(c["must_fall_below_y"]))
            x = c["unknown_ordinal"]
            for field, higher in (("must_exceed_ordinal", True), ("must_fall_below_ordinal", False)):
                i, j = sorted((x, c[field]))
                pair = exactly_one(self.groups[date_key(c)], i=i, j=j)
                target = x if higher else c[field]
                favoured = i if pair["b_numerator"] > pair["h_numerator"] else j
                self.assertNotEqual(pair["h_numerator"], pair["b_numerator"])
                self.assertEqual(target == favoured, c["side"] == "LOWER")

    def test_saved_vectors(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "new"
            run(ROOT, out)
            by_id = defaultdict(dict)
            with (out / "witnesses.csv").open(encoding="utf-8") as f:
                for r in csv.DictReader(f):
                    k = date_key(r)
                    i, value = int(r["ordinal"]), Q(r["assigned_y"])
                    sec, y = inventory(self.groups[k])[i]
                    self.assertEqual(sec, r["security_id"])
                    self.assertGreaterEqual(value, -1)
                    if y is not None:
                        self.assertEqual(value, y)
                    self.assertNotIn(i, by_id[k, r["side"]])
                    by_id[k, r["side"]][i] = value
            self.assertEqual(len(by_id), 66)
            for (k, side), vector in by_id.items():
                self.assertEqual(len(vector), 16)
                total = Q()
                for r in self.groups[k]:
                    a, b = vector[r["i"]], vector[r["j"]]
                    targets = (0, 1) if a == b else (int(a > b),)
                    total += average([(Q(r["b_numerator"], 120)-y)**2 -
                                      (Q(r["h_numerator"], 120)-y)**2 for y in targets])
                limit = exactly_one(self.limits, year=k[0], signal=k[1])
                self.assertEqual(total/120, Q(limit[side.lower()+"_exact"]))

    def test_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "new"
            run(ROOT, out)
            self.assertEqual(len(list(out.iterdir())), 11)
            for name in ("scores", "unavailable"):
                content = (out / (name+".csv")).read_bytes()
                self.assertNotIn(b"\r", content)
                rows = list(csv.DictReader(content.decode().splitlines()))
                self.assertEqual(tuple(rows[0])[:6], KEY)
                keys = [(r["year"], r["signal"], int(r["i"]), int(r["j"])) for r in rows]
                self.assertEqual(keys, sorted(set(keys)))
                if name == "scores":
                    self.assertEqual(tuple(rows[0])[6:11], ("status","winner","h_score","b_score","delta"))
                else:
                    self.assertEqual(len(rows), 568)
            overview = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(overview["verified_vectors"], 66)
            self.assertEqual(overview["limits"]["trading"], "STOP")
            chapter = (out / "section.md").read_text(encoding="utf-8")
            self.assertIn("34213/28512000", chapter)
            for link in re.findall(r"\]\(([^)]+)\)", chapter):
                self.assertTrue((out/link).is_file() if link.endswith(".csv") else (HERE/"output"/link).is_file())
