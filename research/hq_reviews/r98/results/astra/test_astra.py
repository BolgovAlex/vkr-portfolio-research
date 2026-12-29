"""Проверки совпадающих скачков и прямая подстановка в независимую формулу"""

import csv
from fractions import Fraction as Q
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))

from astra_model import Fill, MODELS, MAX, common_domain, linear_bound, packet
from astra_steps import (events, cells, clip, pair_row, leader_row, order, changes,
                         rankings, discrepancy)
import run


def trade(m, cents, qty):
    return Fill(m, cents, qty, cents+5 if qty > 0 else cents-5, "T1", "TEST")


def small(start):
    # На 100 одновременно меняются обе цены, на 50 и 150 только цена H
    both = [trade("B", 100, 2), trade("H", 200, 1)]
    nav = {"B": 100000+start, "H": 100000, "M": 1000}
    return list(cells(nav, events(both)))


class Artificial(unittest.TestCase):
    def test_return_and_shared_jumps(self):
        c = small(3000)
        self.assertEqual([(x.lo,x.hi) for x in c], [(0,0),(0,50),(50,100),(100,150),(150,200)])
        self.assertEqual([x.gap("B-H") for x in c], [3000,-7003,3000,-7003,3000])
        r = pair_row("test", "B-H", c, clip(c, 50), Q(50), dict(B=0,H=0), MAX)
        self.assertEqual(r["first_opposite_bp"], 0)
        self.assertEqual(r["first_opposite_included"], 0)
        self.assertEqual(r["first_opposite_witness_bp"], 50)
        self.assertEqual(r["first_return_bp"], 50)
        self.assertEqual(r["first_return_status"], "DIAGNOSTIC_ONLY")
        self.assertEqual(r["strict_reversals"], 4)
        self.assertEqual(r["first_equal_status"], "NOT_REACHED")
        self.assertIsNone(r["linear_root_bp"])

    def test_no_intermediate_order_at_simultaneous_jump(self):
        for gap in (15000, 20006):
            c = small(gap)
            self.assertEqual(changes("test", c, MAX), [])
            self.assertEqual(rankings(c, "")["orders"], "B>H>M")
        self.assertNotIn(MAX, events([trade("H", 200, 1)]))

    def test_equal_but_never_behind(self):
        c = small(10003)
        self.assertEqual(order(c[1].nav), "B=H>M")
        r = pair_row("test", "B-H", c, c[:1], Q(0), dict(B=1,H=1), MAX)
        self.assertEqual(r["first_mode"], "TIE")
        self.assertEqual(r["first_nonstrict_status"], "DIAGNOSTIC_ONLY")
        self.assertEqual(r["first_opposite_status"], "NOT_REACHED")
        leader = leader_row("test", c, c, MAX, dict(B=1,H=1,M=1), MAX)
        self.assertEqual(leader["min_lead_micro"], 0)
        self.assertEqual(leader["common_leaders"], "BH")
        self.assertIsNone(leader["first_behind_bp"])

    def test_two_kinds_of_loss_and_last_endpoint(self):
        c = list(cells(dict(B=100,H=90,M=20), {Q(50): {"B":10}, Q(100): {"B":1}}))
        r = leader_row("test", c, clip(c,100), Q(100), dict(B=Q(1,20),H=0,M=0), MAX)
        self.assertEqual(r["first_loss_bp"], 50)
        self.assertEqual(r["first_loss_status"], "IN_DOMAIN")
        self.assertEqual(r["first_behind_bp"], 100)
        self.assertEqual(r["first_behind_status"], "DIAGNOSTIC_ONLY")
        self.assertEqual(r["linear_loss_bp"], 200)
        self.assertEqual(r["linear_loss_included"], 1)
        self.assertIsNone(r["linear_behind_bp"])

    def test_clipping_and_unattained_supremum(self):
        v = clip(small(3000), Q(5,3))
        self.assertEqual(v[-1].hi, Q(5,3))
        self.assertEqual(len(clip(v, Q(0))), 1)
        self.assertFalse(clip(v,None))
        r = discrepancy("B-H",v,3000,Q(1))
        self.assertEqual((r["error_sup_micro_q"],r["error_at_bp"],r["error_attained"]), (10003,0,0))
        self.assertEqual(discrepancy("B-H",v,3000,Q(0))["error_attained"],1)

    def test_unknown_not_full(self):
        self.assertEqual(common_domain([{"status":"UNKNOWN","last_bp":""}]), ("UNKNOWN",None))
        self.assertEqual(common_domain([{"status":"EMPTY","last_bp":""}]), ("EMPTY",None))

    def test_fee_and_reserve(self):
        buy, sale = trade("B",100,1), trade("B",100,-1)
        self.assertEqual((buy.tick,sale.tick),(10003,9997))
        def p(signal, cash):
            return dict(signal=signal, cash_micro=str(cash), day_cash_micro=str(cash),
                        reserve_micro="1000", prior_status="PASS", sell_micro="0",
                        sale_status="NO_RECORDED_SALE", first_zero="")
        entries = [(p("a",1000),[buy]), (p("b",1100),[buy])]
        r = linear_bound(entries)
        self.assertEqual(r["last_bp"], Q(10000,10003))
        self.assertEqual(r["signal"], "b")
        entries[1][0]["prior_status"] = "UNKNOWN"
        self.assertEqual(linear_bound(entries)["status"], "UNKNOWN")

    def test_unrecorded_purchase_still_reserved(self):
        keys = dict(year="2020", model="B", month="1", signal="S", execution="E")
        p = dict(**keys, submitted="1", recorded="0", buy_micro="0", sell_micro="0",
                 fees_micro="0", reserve_micro="1000300")
        o = dict(**keys, status="UNKNOWN", price_cents="", submitted="1", limit_cents="100", filled="")
        self.assertEqual(packet(p,[o]), [])
        with self.assertRaises(ValueError):
            packet(p,[dict(o,filled="0")])
        with self.assertRaises(ValueError):
            packet(dict(p,reserve_micro="0"),[o])


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tables = run.load(ROOT)
        cls.data = {y: run.solve_year(tables, y) for y in run.YEARS}
        cls.nav = {(p["year"],p["model"]):int(p["nav_micro"]) for p in tables["years"]}
        cls.terms = {}
        for r in tables["orders"]:
            if r["status"] == "RECORDED":
                q = int(r["filled"])
                amount = abs(q)*10000+3*q
                cls.terms.setdefault((r["year"],r["model"]), []).append((int(r["price_cents"]),amount))

    def direct(self, year, rate):
        n,d = rate.numerator, rate.denominator*10000
        return {m:self.nav[year,m]-sum(((c*n+d-1)//d)*a for c,a in self.terms[year,m])
                for m in MODELS}

    def test_unknown_prior_preserves_independent_results(self):
        tables = run.load(ROOT)
        year = {k: [r for r in rows if r["year"] == "2020"] for k, rows in tables.items()}
        for p in year["packets"]:
            if p["model"] == "B" and int(p["month"]) >= 5:
                p["prior_status"] = "UNKNOWN"
        for c in year["controls"]:
            if c["model"] == "B" and int(c["month"]) >= 5:
                c.update(cash_status="UNKNOWN", slack_micro="")
        for d in year["domain"]:
            if d["model"] == "B":
                d.update(status="UNKNOWN", last_bp="")

        data = run.model.prepare(year, "2020")
        self.assertEqual((data["status"], data["last"]), ("UNKNOWN", None))
        self.assertEqual((data["linear_status"], data["linear_last"]), ("UNKNOWN", None))
        # У B при 10 б.п. условный дефицит на 30 апреля нельзя считать доказанным
        for rate in (0, 10):
            self.assertEqual(data["issues"]["B"][rate][0], ("2020-04-30", "B/UNKNOWN"))
        self.assertTrue(any("LIMIT" in reason for _, reason in data["issues"]["B"][150]))

        with TemporaryDirectory() as tmp, patch.object(run, "load", return_value=tables):
            out = Path(tmp)/"result"
            info = run.run(ROOT, out)
            self.assertEqual(info["status"], "UNKNOWN")
            self.assertEqual(info["unknown_prior"], [
                dict(year="2020", signal="2020-04-30", reasons="B/UNKNOWN")])
            self.assertEqual(info["years"][0], self.data["2019"]["leaders"][0])
            self.assertEqual(info["years"][2], self.data["2021"]["leaders"][0])
            self.assertIsNone(info["years"][1]["min_lead_micro"])
            text = (out/"section.md").read_text(encoding="utf-8")
            for part in ("2019", "2021", "2020-04-30", "B/UNKNOWN"):
                self.assertIn(part, text)

            def read(name):
                with (out/(name+".csv")).open(encoding="utf-8") as f:
                    return [r for r in csv.DictReader(f) if r["year"] == "2020"]

            checks = {r["bp"]: r for r in read("checks")}
            self.assertEqual(checks["0"]["status"], "UNKNOWN")
            self.assertEqual(checks["0"]["first_obstacle"], "2020-04-30")
            self.assertEqual(checks["50"]["status"], "FAIL")
            pairs = {r["pair"]: r for r in read("pairs")}
            self.assertTrue(all(not r["min_micro"] and not r["max_micro"] for r in pairs.values()))
            self.assertEqual(pairs["B-H"]["first_opposite_bp"], "70000/593")
            self.assertEqual(pairs["B-H"]["first_opposite_status"], "NO_DOMAIN")
            b = next(r for r in read("continuous") if r["model"] == "B")
            self.assertEqual((b["status"], b["price_bp"], b["reserve_bp"]),
                             ("UNKNOWN", "264000/4051", ""))
        # Пустой остаток не отменяет сверку остальных полей той же строки
        c = next(r for r in year["controls"] if r["model"] == "B" and r["month"] == "5")
        c["buy_extra_micro"] = str(int(c["buy_extra_micro"])+1)
        with self.assertRaisesRegex(ValueError, "Контроль поправок"):
            run.model.prepare(year, "2020")

    def test_all_common_values_independently(self):
        for year, result in self.data.items():
            r, = result["leaders"]
            last = r["last_bp"]
            # Для архива строим множество правых концов по отдельным строкам
            ends = {Q(0),last}
            for m in MODELS:
                for c,_ in self.terms[year,m]:
                    ends.update(Q(10000*k,c) for k in range(1, 1+int(last*c//10000)))
            self.assertEqual(len(ends),r["cells_common"])
            states = {b:self.direct(year,b) for b in ends}
            self.assertEqual({order(s) for s in states.values()}, {r["common_orders"]})
            distances = {b:sorted(s.values(),reverse=True) for b,s in states.items()}
            self.assertEqual(min(v[0]-v[1] for v in distances.values()), r["min_lead_micro"])
            for p in result["pairs"]:
                i,j = p["pair"].split("-")
                gaps = {b:s[i]-s[j] for b,s in states.items()}
                self.assertEqual(min(gaps.values()),p["min_micro"])
                self.assertEqual(max(gaps.values()),p["max_micro"])
                for key in ("min","max"):
                    self.assertEqual(gaps[p[key+"_bp"]],p[key+"_micro"])
                self.assertGreater(p["min_micro"]*p["max_micro"],0)

    def test_changes_and_open_endpoints(self):
        for year, result in self.data.items():
            for r in result["changes"]:
                a = self.direct(year,r["boundary_bp"])
                b = self.direct(year,r["after_witness_bp"])
                i,j = r["pair"].split("-")
                self.assertEqual((a[i]-a[j], b[i]-b[j]),(r["at_micro"],r["right_micro"]))
                self.assertLess(r["at_micro"]*r["right_micro"],0)
                self.assertEqual(r["after_included"],0)
                self.assertEqual(r["after_status"],"DIAGNOSTIC_ONLY")
        self.assertEqual([len(x["changes"]) for x in self.data.values()],[0,4,0])
        row, = self.data["2020"]["leaders"]
        self.assertEqual(row["first_loss_bp"], Q(70000,593))
        self.assertEqual(row["first_return_bp"], Q(25625,217))
        self.assertEqual(row["linear_loss_bp"], Q(6591074810000,55454015663))
        self.assertEqual(row["linear_last_bp"], Q(1441939600000,397490245819))
        self.assertEqual(row["cash_slack_at_micro"],681536)
        self.assertEqual(row["cash_slack_right_micro"],-568089)

    def test_every_compressed_order(self):
        for y,result in self.data.items():
            records = result["orders"]
            self.assertEqual(records[0]["left_included"],1)
            self.assertEqual(records[-1]["right_bp"],200)
            for i,r in enumerate(records):
                if i:
                    self.assertEqual(r["left_bp"],records[i-1]["right_bp"])
                    self.assertFalse(r["left_included"])
                for b in (r["witness_bp"],r["right_bp"]):
                    self.assertEqual(order(self.direct(y,b)),r["order"])

    def test_summary(self):
        combined = {k:[r for data in self.data.values() for r in data[k]] for k in self.data["2019"]}
        info = run.summary(combined)
        self.assertEqual((len(combined["pairs"]),len(combined["checks"])),(9,24))
        self.assertEqual((info["recorded"],info["unknown"]),(1387,25))
        self.assertEqual(info["intervals_including_zero"],166411)
        self.assertEqual(info["status"],"OK")
        json.dumps(info,default=str)
