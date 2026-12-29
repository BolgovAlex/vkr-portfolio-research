"""Проверки R94 на разрешенных границах окон и аналитических примерах"""

from collections import Counter
from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
from math import prod
from pathlib import Path
import sys
import unittest
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import growth as g
import run
import simplex as sx


def direct(ratio):
    with localcontext() as ctx:
        ctx.prec = 150
        return Q(10_000*(D(ratio.numerator)/D(ratio.denominator)).ln())


class Data(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = g.read_rows(HERE.parents[4])
        cls.report, cls.tables, cls.svg = run.study(cls.raw)
        cls.panel = cls.tables["panel"]
        cls.index = {(r["year"], r["window"], r["model"]): r for r in cls.raw}
        _, _, values = g.measure(cls.raw)
        cls.annual, cls.diff, _ = sx.annual_data(values)

    def test_contract_coverage(self):
        self.assertEqual(len(self.index), 135)
        self.assertEqual(len(self.panel), 135)
        self.assertEqual(len(self.tables["ranks"]), 45)
        self.assertEqual(list(self.panel[0])[:6], ["year","window","start","end","pair","status"])
        self.assertEqual([(t["year"], t["window"], t["pair"]) for t in self.panel],
                         [(y,w,p) for w in g.WINDOWS for y in g.YEARS for p in g.PAIRS])
        self.assertEqual(self.report["counts"], dict(OK=135, UNKNOWN=0, STOP=0))
        for field, total in (("submitted",1412), ("recorded",1387), ("missing",25)):
            self.assertEqual(sum(r[field] for r in self.report["submissions"]), total)
        for t in self.raw:
            self.assertEqual(int(t["submitted"]), int(t["recorded"])+int(t["missing"]))

    def test_all_direct_ratios_and_logarithms(self):
        for t in self.panel:
            left, right = t["pair"].split("-")
            l, r = (self.index[t["year"], t["window"], m] for m in (left,right))
            for source, field in ((l, "growth_left_q"), (r, "growth_right_q")):
                self.assertEqual((source["start"], source["end"]), (t["start"], t["end"]))
                ratio = Q(D(source["end_usd"]))/Q(D(source["start_usd"]))
                self.assertEqual(t[field], str(ratio))
            ratio = Q(l["end_usd"])*Q(r["start_usd"])/(Q(r["end_usd"])*Q(l["start_usd"]))
            self.assertEqual(t["growth_sign"], "+" if ratio>1 else "-" if ratio<1 else "0")
            log = direct(ratio)
            self.assertLess(abs(g.bp(Q(t["growth_left_q"])) - g.bp(Q(t["growth_right_q"])) - log), g.ERROR)
            self.assertLess(abs(Q(t["growth_diff_bp"])-log), Q(1,10**18))
        self.assertEqual(g.bp(Q(1)), 0)
        self.assertEqual(g.bp(Q(10,9)), -g.bp(Q(9,10)))

    def test_windows_link_only_within_year(self):
        for y in g.YEARS:
            for m in g.MODELS:
                parts = [self.index[y, str(i), m] for i in range(13)]
                year = self.index[y, "YEAR", m]
                core = self.index[y, "CORE", m]
                self.assertEqual(Q(year["start_usd"]), 100_000)
                for i in range(12):
                    self.assertEqual(parts[i]["end"], parts[i+1]["start"])
                    self.assertEqual(Q(parts[i]["end_usd"]), Q(parts[i+1]["start_usd"]))
                for win, chain in ((core, parts[1:-1]), (year, parts)):
                    self.assertEqual(win["start"], chain[0]["start"])
                    self.assertEqual(win["end"], chain[-1]["end"])
                    self.assertEqual(Q(win["end_usd"])/Q(win["start_usd"]),
                                     prod(Q(x["end_usd"])/Q(x["start_usd"]) for x in chain))

    def test_breakdown_and_opposite_signs(self):
        orders = {(r["year"],r["window"]): r for r in self.tables["ranks"]}
        for t in orders.values():
            self.assertLessEqual(abs(Q(t["B-M_bp"])-Q(t["B-H_bp"])-Q(t["H-M_bp"])), Q(1,10**18))
        for y, ranking in zip(g.YEARS, ("H>M>B","B>H>M","H>M>B")):
            self.assertEqual(orders[y,"YEAR"]["order"], ranking)
            self.assertEqual(orders[y,"CORE"]["order"], ranking)
        self.assertEqual(self.report["parts"]["B-M"], dict(opposite=14, third_wins=9, third_known=33, complete_parts=33))
        for p in g.PAIRS:
            for y in g.YEARS:
                parts = [orders[y,w] for w in g.PARTS]
                self.assertTrue(all(int(row["third_strictly_higher"]) ==
                                    (orders[y,row["window"]]["order"][0] not in p)
                                    for row in self.panel if row["pair"] == p and row["year"] == y))
                self.assertEqual(sum(Q(r[p+"_bp"])*Q(orders[y,"YEAR"][p+"_bp"]) < 0 for r in parts),
                                 next(r["opposite_count"] for r in self.tables["bridges"]
                                      if (r["year"],r["pair"]) == (y,p)))

    def test_partial_and_conflict(self):
        rest = [r for r in self.raw if (r["year"], r["window"], r["model"]) != ("2021","5","B")]
        report, tables, _ = run.study(rest)
        self.assertEqual(report["counts"], dict(OK=133, UNKNOWN=2, STOP=0))
        self.assertEqual(report["parts"]["H-M"]["third_known"], 32)
        for r in tables["panel"]:
            if r["status"] == "UNKNOWN":
                self.assertEqual((r["growth_left_q"],r["growth_diff_bp"],r["growth_sign"]), ("","",""))
                self.assertTrue(r["reason"] and r["growth_right_q"])
        panel, _, _ = g.measure(self.raw + [self.raw[0]])
        self.assertEqual(Counter(t["status"] for t in panel), Counter(OK=133, STOP=2))
        source = self.raw[0]
        self.assertEqual(g.entry([dict(source, end_usd="0")],"2019","YEAR")[0], "STOP")
        self.assertEqual(g.entry([dict(source, end_usd="")],"2019","YEAR")[0], "UNKNOWN")

    def test_exact_tie_and_small_margin(self):
        def changed(val):
            raw = [dict(r, end_usd=val) if (r["year"],r["window"],r["model"]) == ("2019","YEAR","B")
                   else r for r in self.raw]
            return g.measure(raw)[0][0]
        self.assertEqual(changed("119347.619602")["growth_sign"], "0")
        self.assertEqual(changed("119347.61960200000001")["growth_sign"], "+")
        self.assertEqual(changed("119347.61960199999999")["growth_sign"], "-")

    def test_weighted_growth_products(self):
        for r, label in zip(self.tables["weights"], ("H>M>B", "B>H>M", "H>M>B", "B>H>M"), strict=True):
            self.assertEqual(r["order"], label)
            self.assertEqual(sum(Q(r["w"+y+"_q"]) for y in g.YEARS), 1)
            for p in g.PAIRS:
                included = [i for i,y in enumerate(g.YEARS) if not r["case"].endswith(y)]
                ratio = prod(self.annual[p[0]][i]/self.annual[p[-1]][i] for i in included)
                self.assertEqual(g.sign(ratio-1), r[p+"_sign"])
                self.assertLess(abs(Q(r[p+"_bp"])-direct(ratio)/len(included)), Q(1,10**18))
        self.assertGreater(min(self.diff["H-M"]), 21)
        self.assertEqual([r["uniform_sign"] for r in self.tables["ranges"]], ["NO","+","NO"])

    def test_regions_and_ties(self):
        polygons, segments, _, _ = sx.triangle(self.diff)
        self.assertEqual({m:len(v) for m,v in polygons.items()}, {"B":3,"H":4,"M":0})
        self.assertEqual(set(polygons["B"]) & set(polygons["H"]), set(segments["B-H"]))
        self.assertEqual(segments["H-M"], [])
        for p, line in segments.items():
            for v in line:
                self.assertEqual(sum(v), 1)
                self.assertEqual(min(v), 0)
                self.assertEqual(sx.dot(v,self.diff[p]), 0)
                if p == "B-M":
                    self.assertLess(sx.dot(v,self.diff["B-H"]), 0)
                i,j = [k for k in range(3) if v[k] > 0]
                a,b = (direct(self.annual[p[0]][k]/self.annual[p[-1]][k]) for k in (i,j))
                self.assertLess(abs(v[j]-a/(a-b)), Q(1,10**78))
        for m, vertices in polygons.items():
            for v in vertices:
                self.assertGreaterEqual(min(v),0)
                score = {k:sx.dot(v,tuple(map(g.bp,gs))) for k,gs in self.annual.items()}
                self.assertEqual(score[m],max(score.values()))
        def area(v):
            return abs(sum(y[0]*v[i-1][1]-y[1]*v[i-1][0] for i,y in enumerate(v)))
        self.assertEqual(area(polygons["H"])+area(polygons["B"]),1)

    def test_nine_intersections(self):
        events = self.tables["axes"]
        self.assertEqual(Counter(r["event"] for r in events),
                         Counter(LEADER_CHANGE=3, LOWER_TIE=3, OUTSIDE=3))
        for r in events:
            x,y = (Q(r[k]) for k in ("product_zero_q","product_one_q"))
            a,b = direct(x),direct(y)
            self.assertLess(abs(Q(r["weight"])-a/(a-b)), Q(1,10**24))
            if r["pair"] == "H-M":
                self.assertEqual(r["kind"], "OUTSIDE")
            elif r["pair"] == "B-M":
                self.assertEqual((r["leader_before"],r["leaders_at"],r["leader_after"]),("H","H","H"))
            else:
                self.assertEqual(r["leaders_at"],"B=H")
                self.assertNotEqual(r["leader_before"],r["leader_after"])
        for y in g.YEARS:
            cells = [r for r in self.tables["intervals"] if r["focus"] == y]
            self.assertEqual(len(cells),7)
            self.assertEqual((Q(cells[0]["start_weight"]), Q(cells[-1]["end_weight"])), (0,1))
            self.assertTrue(all(a["end_weight"] == b["start_weight"] for a,b in zip(cells,cells[1:])))

    def test_svg(self):
        if self.svg is None:
            self.fail("simplex.svg")
        svg = ElementTree.fromstring(self.svg)
        self.assertEqual(svg.attrib["viewBox"],"0 0 1400 910")
        self.assertNotIn("href", self.svg)
        for term in ("2019", "2020", "2021", "Равные веса", "B = M", "B = H", "44,99%", "38,75%"):
            self.assertIn(term,self.svg)
        self.assertEqual(len(svg.findall(".//{*}polygon")),4)


class Endpoints(unittest.TestCase):
    def test_constant_parallel_and_outside(self):
        self.assertEqual(sx.crossing(0,0), ("COINCIDENT", None))
        self.assertEqual(sx.crossing(3,3), ("PARALLEL", None))
        self.assertEqual(sx.crossing(3,2), ("OUTSIDE", Q(3)))
        self.assertEqual(sx.crossing(-1,-3), ("OUTSIDE", Q(-1,2)))

    def test_terminal_ties(self):
        cuts,cells = sx.trace(dict(B=(2,0), H=(2,1), M=(-1,1)))
        self.assertEqual(cuts["B-H"], ("AT_ZERO",0))
        self.assertEqual(cuts["H-M"], ("AT_ONE",1))
        self.assertEqual(cells[0][3],"B=H>M")
        self.assertEqual(cells[-1][3],"H=M>B")

    def test_coincident_and_triple(self):
        cuts, cells = sx.trace(dict(B=(0,2), H=(0,2), M=(1,1)))
        self.assertEqual(cuts["B-H"], ("COINCIDENT", None))
        self.assertEqual(len(cells),5)
        self.assertEqual(cells[2][3],"B=H=M")
        self.assertEqual(cells[-1][3],"B=H>M")
        self.assertEqual(sx.clip(sx.BASIS, (0,0,0)),sx.BASIS)
        self.assertEqual(sx.clip(sx.BASIS, (0,-1,-1)),[sx.BASIS[0]])
