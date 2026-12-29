"""Проверки границ, точности и локальности UNKNOWN"""

import csv
from fractions import Fraction as Q
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))

from astra_geometry import (Book, TARGETS, FEES, PAIRS, Z_MAX, classify, discount,
                            intervals, loss, map_root, nearest, orders, root)
import run


def roots(a, b):
    return [root(a, b, t) for t in TARGETS]


def contains(r, x):
    return ((x > r["lo"] or (x == r["lo"] and r["lo_included"]))
            and (x < r["hi"] or (x == r["hi"] and r["hi_included"])))


class Geometry(unittest.TestCase):
    def test_loss_and_fee_inverse(self):
        self.assertEqual(loss(10, 3), Q(12997, 10_000_000))
        self.assertEqual(Z_MAX, Q(219, 4000))
        for f in FEES:
            for b in (0, Q(1, 3), 10, 500):
                self.assertEqual(discount(loss(b, f), f), b)

    def test_exact_touches_and_order_at_endpoint(self):
        a, b = Book(102, 40), Book(100, 0)
        for left, right, side in ((a, b, "LEFT"), (b, a, "RIGHT")):
            segments = intervals(left, right, roots(left, right), 0)
            for x, band, order, contact in (
                    (0, side, side, ""), (375, side, side, side),
                    (Q(375001, 1000), "SMALL", side, ""), (500, "SMALL", "EQUAL", "EQUAL")):
                r, = [v for v in segments if contains(v, x)]
                self.assertEqual((r["band"], r["order"], r["contact"]), (band, order, contact))
            self.assertEqual(segments[-1]["lo"], 500)
        self.assertEqual(root(a, b, "LEFT")["z"], Q(3, 80))
        self.assertEqual(nearest(a, b, root(a, b, "LEFT"))["factor"], 1)

    def test_endpoints_on_usefulness_boundary(self):
        a, b = Book(101, 10), Book(100, 0)
        seq = intervals(a, b, roots(a, b), 0)
        self.assertEqual((seq[-1]["lo"], seq[-1]["hi"], seq[-1]["contact"]), (500, 500, "LEFT"))
        self.assertEqual(seq[-1]["band"], "LEFT")
        c = Book(100, 50)
        r = root(c, b, "EQUAL")
        self.assertEqual(r["z"], 0)
        self.assertEqual(map_root(r, 3)["location"], "BELOW_ZERO")
        self.assertEqual(map_root(r, 0)["location"], "IN_SCOPE")
        self.assertEqual(root(Book(110, 10), b, "EQUAL")["z"], 1)

    def test_parallel_identity_and_no_stocks(self):
        a, b = Book(201, 0), Book(200, 0)
        self.assertEqual(root(a, b, "LEFT")["status"], "ALL")
        self.assertEqual(root(b, a, "RIGHT")["status"], "ALL")
        self.assertEqual(root(a, a, "EQUAL")["status"], "ALL")
        self.assertEqual(root(a, b, "EQUAL")["status"], "NONE")
        self.assertEqual(root(Book(200, 25), Book(100, 50), "EQUAL")["reason"], "OUTSIDE_UNIT")
        r, = intervals(a, b, roots(a, b), 50)
        self.assertEqual((r["lo"], r["hi"], r["contact"]), (0, 500, "LEFT"))
        self.assertEqual(a.value(1), a.nav)
        self.assertEqual(run.sensitivity(Book(200, 100), Book(100, 50))["log_direction"], "CONSTANT")

    def test_zero_endpoint_has_no_ratio(self):
        a, b = Book(120, 120), Book(100, 100)
        self.assertEqual(root(a, b, "EQUAL")["z"], 1)
        self.assertEqual(root(a, b, "LEFT")["reason"], "UNDEFINED_RATIO")
        last = intervals(a, b, roots(a, b))[-1]
        self.assertEqual((last["lo"], last["order"], last["band"]), (1, "EQUAL", "UNKNOWN"))

    def test_all_cuts_and_simultaneous_ties(self):
        a, b = Book(102, 90), Book(100, 0)
        seq = intervals(a, b, roots(a, b), 0)
        self.assertEqual([r["contact"] for r in seq if r["contact"]], ["LEFT", "EQUAL", "RIGHT"])
        books = {"B": Book(104, 100), "H": Book(102, 50), "M": Book(100, 0)}
        rs = [root(books[p[0]], books[p[2]], "EQUAL") for p in PAIRS]
        r, = [t for t in orders(books, rs) if contains(t, Q(1, 25))]
        self.assertEqual((r["lo"], r["hi"], r["leaders"]), (Q(1, 25), Q(1, 25), "B=H=M"))

    def test_missing_value(self):
        self.assertEqual(classify(None, 100), ("UNKNOWN", "UNKNOWN"))
        self.assertTrue(all(r["status"] == "UNKNOWN" for r in roots(None, Book(100, 5))))


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = run.load(ROOT)
        cls.t = run.analyze(cls.raw)
        cls.values = {(r["year"], r["model"], int(r["b"]), int(r["f"])): Q(r["value_micro"])
                      for r in cls.raw}

    def test_all_observations(self):
        rows = self.t["gaps"]
        self.assertEqual(len({(r["year"], r["pair"], r["b"], r["f"]) for r in rows}), 270)
        for r in rows:
            a, b = (self.values[r["year"], m, r["b"], r["f"]] for m in r["pair"].split("-"))
            self.assertEqual(r["difference_micro"], a-b)
            self.assertLess(abs(float(r["log_bp"])-1e4*math.log(float(a/b))), 1e-6)
            band = "LEFT" if a/b >= Q(201, 200) else "RIGHT" if b/a >= Q(201, 200) else "SMALL"
            self.assertEqual(r["band"], band)
            self.assertEqual(band == "SMALL", r["pair"] == "H-M")

    def test_all_roots_and_fee_intervals(self):
        data = {(r["year"], r["model"]): (Q(r["nav_micro"]), Q(r["stocks_micro"]))
                for r in self.raw if r["b"] == r["f"] == "0"}
        for r in self.t["roots"]:
            (a, s), (b, t) = (data[r["year"], m] for m in r["pair"].split("-"))
            k = TARGETS[r["target"]]
            first, last = a/b-k, (a-s)/(b-t)-k
            if first*last < 0:
                z = r["z"]
                self.assertEqual(r["status"], "ROOT")
                self.assertEqual((a-s*z)/(b-t*z), k)
                self.assertGreater(z, Z_MAX)
            else:
                self.assertEqual(r["status"], "NONE")
        self.assertEqual(len(self.t["thresholds"]), 162)
        for r in self.t["thresholds"]:
            if r["status"] == "ROOT":
                self.assertGreater(r["b"], 500)
                self.assertEqual(loss(r["b"], r["f"]), r["z"])
        self.assertEqual(len(self.t["intervals"]), 54)
        for r in self.t["intervals"]:
            self.assertEqual((r["lo"], r["hi"], r["lo_included"], r["hi_included"]), (0, 500, 1, 1))
            for x in (0, 500):
                values = [self.values[r["year"], m, x, r["f"]] for m in r["pair"].split("-")]
                self.assertEqual(classify(*values), (r["order"], r["band"]))

    def test_partition_coverage_and_no_lost_endpoint(self):
        for y in run.YEARS:
            for p in PAIRS:
                rows = [r for r in self.t["z_intervals"] if (r["year"], r["pair"]) == (y, p)]
                self.assertEqual((rows[0]["lo"], rows[-1]["hi"]), (0, 1))
                for l, r in zip(rows, rows[1:]):
                    self.assertEqual(l["hi"], r["lo"])
                    self.assertEqual(l["hi_included"]+r["lo_included"], 1)
                for x in (0, 1, Z_MAX, *(r["witness"] for r in rows)):
                    self.assertEqual(sum(bool(contains(r, x)) for r in rows), 1)
                for r in self.t["roots"]:
                    if (r["year"], r["pair"]) == (y, p) and r["status"] == "ROOT":
                        hit, = [v for v in rows if contains(v, r["z"])]
                        self.assertEqual(hit["contact"], r["target"])

    def test_nearest(self):
        info = run.summary(self.t)
        self.assertEqual(info["root_counts"], dict(ROOT=17, NONE=10, UNKNOWN=0, ALL=0))
        m = info["nearest_utility"]
        self.assertEqual((m["year"], m["pair"], m["z"]), ("2021", "H-M", 0))
        self.assertEqual(m["numerator_micro"], Q(3090736347, 100))
        self.assertEqual(m["denominator_micro"], 112116862094)
        near = info["nearest_utility_root"]
        self.assertEqual(near["b"], Q(721029644500, 1364291663))
        self.assertEqual(near["f"], 50)
        self.assertEqual(info["nearest_order"]["numerator_micro"], 223811321)
        self.assertEqual([r["loss_rival"] for r in self.t["leaders"]], ["B", "", "B"])

    def test_missing_component_through_output(self):
        data = run.load(ROOT)
        for r in data:
            if r["year"] == "2020" and r["model"] == "B":
                r["stocks_micro"] = ""
        with TemporaryDirectory() as tmp, patch.object(run, "load", return_value=data):
            out = Path(tmp)/"result"
            info = run.run(ROOT, out)
            self.assertEqual((info["status"], info["missing_comparisons"]), ("UNKNOWN", 60))
            self.assertNotIn("nearest_utility", info)
            self.assertEqual(info["root_counts"]["UNKNOWN"], 6)
            with (out/"gaps.csv").open(encoding="utf-8") as f:
                for r in csv.DictReader(f):
                    if r["year"] == "2020" and "B" in r["pair"]:
                        self.assertEqual((r["difference_micro"], r["log_bp"], r["band"]), ("", "", "UNKNOWN"))
                        self.assertIn("stocks_micro", r["reason"])
                    else:
                        self.assertEqual(r["status"], "OK")
            self.assertIn("UNKNOWN", (out/"section.md").read_text(encoding="utf-8"))

    def test_single_blank_result(self):
        data = run.load(ROOT)
        data[0]["value_micro"] = ""
        t = run.analyze(data)
        self.assertEqual(sum(r["status"] == "UNKNOWN" for r in t["gaps"]), 2)
        self.assertEqual(t["roots"], self.t["roots"])
