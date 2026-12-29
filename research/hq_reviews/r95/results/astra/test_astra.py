"""Проверки на двух разрешенных CSV и точных примерах равенства"""

from collections import Counter
from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
from itertools import product
from math import prod
from pathlib import Path
import sys
import unittest
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import circular as c
import figure
import inputs
import run
import study


def direct(q):
    with localcontext() as ctx:
        ctx.prec = 130
        return Q(10_000*(D(q.numerator)/D(q.denominator)).ln())


def point(q):
    return c.Endpoint(q, q, Q())


class Equalities(unittest.TestCase):
    def test_strict_rules(self):
        target, one = Q(201,200), Q(1)
        self.assertEqual(c.effect(target,point(target),point(2*one)), "POSITIVE")
        self.assertEqual(c.effect(1/target,point(one/2),point(1/target)), "CONTROL")
        self.assertEqual(c.effect(target,point(one),point(target)), "UNCERTAIN")
        self.assertEqual(c.effect(1/target,point(1/target),point(one)), "UNCERTAIN")
        self.assertEqual(c.effect(one,point(one),point(one)), "EQUIVALENT")
        self.assertEqual(c.effect(one,point(one),point(target)), "UNCERTAIN")
        self.assertEqual(c.effect(one,point(1/target),point(one)), "UNCERTAIN")
        self.assertEqual(c.effect(one,point(1/target + Q(1,10**40)),
                                  point(target - Q(1,10**40))), "EQUIVALENT")

    def test_interpolation_on_log_scale(self):
        x = c.Endpoint(Q(1,2),Q(2),Q(1,2))
        self.assertEqual(x.compare(Q(1)),0)
        self.assertEqual(x.mean,0)
        end = c.Endpoint(c.TARGET/8,2*c.TARGET,Q(3,4))
        self.assertEqual(end.compare(c.TARGET),0)
        self.assertLess(end.compare(c.TARGET+Q(1,10**100)),0)
        self.assertGreater(end.compare(c.TARGET-Q(1,10**100)),0)

    def test_weighted_percentile_and_rank_zero(self):
        atoms = [(Q(1,2),c.Mass(1,0)),(Q(1),c.Mass(1,2)),(Q(3),c.Mass(2,2))]
        lo, info = c.percentile(atoms,"exact",Q(1,40))
        self.assertEqual((lo.left,lo.right,lo.alpha),(Q(1,2),1,Q(3,40)))
        self.assertEqual((info["rank0"],info["rank1"]),(0,1))
        lo, _ = c.percentile(atoms,"mc",Q(1,40))
        self.assertEqual(lo.mean,0)
        hi, _ = c.percentile(atoms,"mc",Q(1))
        self.assertEqual(hi.mean,c.bp(Q(3))/12)

    def test_one_year_wrap_only(self):
        v = list(map(Q,range(1,13)))
        self.assertEqual(c.block_products(v,3)[11], 12*1*2)
        self.assertEqual(c.block_products(v,6)[10],11*12*1*2*3*4)
        self.assertEqual(set(c.block_products(v,12)),{prod(v)})
        with self.assertRaises(ValueError):
            c.block_products(v+v,6)


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = HERE.parents[4]
        cls.raw = list(inputs.source(root,"r95/shared/months.csv"))
        cls.indices = inputs.indices(inputs.source(root,"r68/shared/starts_12.csv"))
        cls.tables = study.analyze(cls.raw,cls.indices)
        cls.panel = {(r["year"],r["pair"]):r for r in cls.tables["panel"]}
        cls.combos = {(r["year"],r["pair"],r["block"]):r for r in cls.tables["intervals"]}
        cls.monthly = {(r["year"], r["pair"], r["month"]):r for r in cls.tables["monthly"]}

    def test_panel_and_months(self):
        self.assertEqual(len(self.panel),9)
        self.assertEqual(len(self.monthly),108)
        self.assertEqual(len(self.combos),27)
        self.assertEqual(len(self.tables["percentiles"]),108)
        self.assertEqual(run.PANEL[:4],["year","pair","status","reason"])
        for (year,pair), r in self.panel.items():
            self.assertEqual(set(r),set(run.PANEL))
            self.assertEqual(r["status"],"OK")
            self.assertEqual(r["effect_case"],"UNCERTAIN")
            self.assertEqual(self.monthly[year,pair,1]["start"], f"{int(year)-1}-12-31")
            self.assertEqual(self.monthly[year,pair,12]["end"], year+"-12-31")
            ends = {v["model"]:Q(v["end_nav_usd"]) for v in self.raw
                    if v["year"]==year and v["month"]=="12"}
            relative = ends[pair[0]]/ends[pair[2]]
            self.assertEqual(Q(r["year_ratio_q"]), relative)
            ratio = prod(Q(self.monthly[year,pair,i]["ratio_q"]) for i in range(1,13))
            self.assertEqual(ratio,relative)
            self.assertLess(abs(Q(r["mean_bp"])-direct(relative)/12), Q(1,10**18))
            self.assertEqual(r["year_sign"], "+" if relative>1 else "-")
            self.assertLess(abs(Q(r["distance_bp"])-abs(abs(direct(relative)/12)-c.DELTA)), Q(1,10**18))
            self.assertLess(abs(Q(r["delta_bp"])-direct(Q(201,200))/12), Q(1,10**18))

    def test_decomposition(self):
        for y in inputs.YEARS:
            for i in range(1,13):
                bm,bh,hm = [self.monthly[y,p,i] for p in inputs.PAIRS]
                self.assertEqual(Q(bm["ratio_q"]),Q(bh["ratio_q"])*Q(hm["ratio_q"]))
                self.assertLessEqual(abs(Q(bm["d_bp"])-Q(bh["d_bp"])-Q(hm["d_bp"])), Q(1,10**18))
        self.assertEqual([self.panel[y,"B-M"]["year_sign"] for y in inputs.YEARS],["-","+","-"])
        self.assertTrue(all(self.panel[y,"H-M"]["practical_side"]=="INSIDE" for y in inputs.YEARS))
        for r in self.tables["averages"]:
            v = [direct(Q(self.panel[y,r["pair"]]["year_ratio_q"]))/12 for y in inputs.YEARS]
            for k, expected in (("equal_mean_bp",sum(v)/3), ("min_mean_bp",min(v)), ("max_mean_bp",max(v))):
                self.assertLess(abs(Q(r[k])-expected), Q(1,10**18))

    def test_all_intervals_by_expanded_draws(self):
        # Независимый контроль на 130 цифрах через полное развертывание обоих списков стартов
        scale = 10**60
        for (y,p), panel in self.panel.items():
            values = [round(scale*direct(Q(self.monthly[y,p,i]["ratio_q"]))) for i in range(1,13)]
            for length in (6,3,12):
                results = self.combos[y,p,length]
                circle = values+values
                sums = [sum(circle[i:i+length]) for i in range(12)]
                for method, picks in (("mc",self.indices[length]),
                                      ("exact",product(range(12),repeat=12//length))):
                    full = sorted(sum(sums[i] for i in pick) for pick in picks)
                    self.assertEqual(len(full),10_000 if method=="mc" else 12**(12//length))
                    self.assertEqual(len(set(full)),results[method+"_distinct"])
                    self.assertEqual(results[method+"_case"],"DEGENERATE" if length==12 else "UNCERTAIN")
                    for k,tail in ((1,"low"),(39,"high")):
                        idx,rem = divmod((len(full)-1)*k,40)
                        expected = Q(full[idx]*(40-rem)+full[idx+1]*rem,40*12*scale)
                        self.assertLess(abs(expected-Q(results[f"{method}_{tail}_bp"])),Q(1,10**18))
                        if length == 6:
                            self.assertEqual(results[f"{method}_{tail}_bp"],panel[f"{method}6_{tail}_bp"])

    def test_full_mass_and_opposite_starts(self):
        support = {}
        for r in self.tables["support"]:
            key = r["year"],r["pair"],r["block"]
            support.setdefault(key,[]).append(r)
        self.assertEqual(len(support),27)
        for (year,pair,n), rows in support.items():
            self.assertEqual(len(rows),{3:1363,6:73,12:1}[n])
            self.assertEqual(sum(r["exact_count"] for r in rows),12**(12//n))
            self.assertEqual(sum(r["mc_count"] for r in rows),10_000)
            self.assertEqual(sum(r["mc_count"]>0 for r in rows),{3:1329,6:73,12:1}[n])
            center = Q(self.panel[year,pair]["year_ratio_q"])
            if n==6:
                self.assertEqual(Counter(r["exact_count"] for r in rows),Counter({1:12,2:60,12:1}))
                for l,r in zip(rows,reversed(rows)):
                    self.assertEqual(Q(l["product_q"])*Q(r["product_q"]),center**2)
                    self.assertEqual(l["exact_count"],r["exact_count"])
            if n==12:
                self.assertEqual(Q(rows[0]["product_q"]),center)
            for x in rows:
                self.assertTrue(all(1 <= int(k) <= 12 for k in x["starts"].split()))

    def test_variance_and_attainment(self):
        for r in self.tables["spread"]:
            y,p = r["year"],r["pair"]
            values = [direct(Q(self.monthly[y,p,i]["ratio_q"])) for i in range(1,13)]
            sums = [sum((values+values)[i:i+6]) for i in range(12)]
            draws = [(a+b)/12 for a,b in product(sums,repeat=2)]
            variance = sum((x-sum(values)/12)**2 for x in draws)/144
            self.assertLess(abs(Q(r["variance_bp2"])-variance),Q(1,10**18))
            self.assertEqual(r["min_starts"],str(sums.index(min(sums))+1))
            self.assertEqual(r["max_starts"],str(sums.index(max(sums))+1))
            self.assertLess(abs(Q(r["min_mean_bp"])-min(draws)),Q(1,10**18))
            self.assertLess(abs(Q(r["max_mean_bp"])-max(draws)),Q(1,10**18))

    def test_percentile_examples(self):
        for r in self.tables["percentiles"]:
            y,p,n = r["year"],r["pair"],r["block"]
            vals = [Q(self.monthly[y,p,i]["ratio_q"]) for i in range(1,13)]
            for k in ("0","1"):
                starts = [int(i)-1 for i in r["starts"+k].split()]
                ratio = prod(vals[(i+j)%12] for i in starts for j in range(n))
                self.assertLess(abs(Q(r["value"+k+"_bp"])-direct(ratio)/12),Q(1,10**18))
                if r["method"] == "mc":
                    self.assertIn(tuple(starts),self.indices[n])
                if y=="2020" and p=="B-M" and n==6:
                    target = [4,5] if r["tail"]=="low" else [10,11]
                    self.assertEqual(sorted(i+1 for i in starts),target)

    def test_incomplete_or_conflicting_input(self):
        groups = inputs.group(self.raw)
        bad = ("2019","B")
        groups[bad] = groups[bad][:-1]
        failed = inputs.year_data(groups,"2019")
        self.assertEqual({s for s,_,_ in failed.values()},{"UNKNOWN"})
        self.assertEqual(inputs.year_data(groups,"2020")["B"][0],"OK")
        groups = inputs.group(self.raw)
        groups[bad][0] = dict(groups[bad][0], end="2019-01-30")
        self.assertEqual(inputs.year_data(groups,"2019")["M"][0],"STOP")
        groups = inputs.group(self.raw)
        groups[bad][0] = dict(groups[bad][0], end_nav_usd="")
        missing = inputs.year_data(groups,"2019")
        self.assertEqual([missing[m][0] for m in inputs.BOOKS],["UNKNOWN","OK","OK"])
        groups[bad][0] = dict(groups[bad][0], end_nav_usd="0")
        self.assertEqual(inputs.year_data(groups,"2019")["B"][0],"STOP")

    def test_bad_indices(self):
        row = dict(draw="0",block="6",starts="0 11")
        for bad in ([row], [row,row], [dict(row,starts="0 12")], [dict(row,starts="0")],
                    [dict(row,draw="-1")], [dict(row,block="4")]):
            with self.assertRaises(ValueError):
                inputs.indices(bad)

    def test_figure(self):
        data = figure.plot(self.tables["panel"])
        root = ElementTree.fromstring(data)
        self.assertNotIn("href",data)
        self.assertEqual(len(root.findall(".//{*}circle")),10)
        for t in ("2019","2020","2021","10 000","144","4,16","H-M","B-H","B-M"):
            self.assertIn(t,data)
