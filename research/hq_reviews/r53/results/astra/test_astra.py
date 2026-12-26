"""Авторские проверки на пяти закрепленных входах и граничных примерах"""

import csv
import hashlib
import json
import sys
import unittest
from fractions import Fraction as F
from math import lcm
from pathlib import Path
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from caps import pieces, zeros
from scoring import METRICS, coverage, pinball, sign
from source import BOOKS, FORECASTS, METHODS, SCOPE, V, prepare, read, returns

OUT = HERE / "output"


def rows(table):
    with (OUT / (table+".csv")).open(encoding="utf-8") as file:
        return list(csv.DictReader(file))


def binary(x):
    return F(*x.as_integer_ratio())


def raw_projection(model, t, tables):
    if model == "I":
        return sum(t)/20
    money = F(0)
    for r in tables["portfolio"]:
        if r["model"] == model:
            i = int(r["index0"])
            p = int(tables["assets"][i]["entry_cents"])
            money += int(r["shares"])*p*10000*t[i]-int(r["fee_micro"])
    return money/V


def all_pairs(xs):
    # Все 3600 упорядоченных пар в целых единицах общего знаменателя
    scale = lcm(*(x.denominator for x in xs))
    ints = [x.numerator*(scale//x.denominator) for x in xs]
    return F(sum(abs(x-y) for x in ints for y in ints), 2*60*60*scale)


class TestAstra(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = read(HERE.parents[4])
        cls.sample = prepare(cls.raw)
        cls.gaps = {(r["metric"], r["symbol"]): F(r["gap"]) for r in rows("ranking")}

    def test_inputs(self):
        for table in ("assets", "portfolio"):
            records = self.raw[table]
            self.assertEqual(prepare({**self.raw, table: records[::-1]}), self.sample)
            with self.assertRaises((ValueError, KeyError)):
                prepare({**self.raw, table: records[:-1]+records[:1]})
        invalid = dict(self.raw["B"], once=self.raw["B"]["once"][:-1])
        with self.assertRaisesRegex(ValueError, "STOP"):
            prepare(dict(self.raw, B=invalid))
        values = self.raw["forecasts"]["history"][0]
        self.assertNotEqual(binary(values[0]), F(str(values[0])))
        self.assertEqual(len(set(self.sample.nodes["HIST"])), 1)

    def test_one_interval(self):
        obs = self.sample.observed
        eligible = {"LNT": 380000, "DG": 320000, "PAYX": 620000, "VZ": 615000}
        for i, a in enumerate(self.raw["assets"]):
            entry = int(a["entry_cents"])
            self.assertEqual(obs["p"][i]+1, F(int(a["end_cents"]), entry))
            self.assertEqual((obs["y"][i]-obs["p"][i])*entry*10000, eligible.get(a["symbol"], 0))
            self.assertEqual((obs["y"][i]-obs["jan"][i])*entry,
                             int(a["end_cents"])-int(a["jan_cents"]))
        example = dict(self.raw["assets"][0], ex="2020-02-03")
        for day, included in (("2020-01-31", False), ("2020-02-03", True)):
            self.assertEqual(returns(example, day, True) > returns(example, day, False), included)
        for m, result, last in (("H", 2139067696, -560200000), ("B", 2841506238, 175570000),
                                ("M", 2140210785, -538550000)):
            self.assertEqual(raw_projection(m, obs["y"], self.raw)*V, result)
            self.assertEqual(result-raw_projection(m, obs["jan"], self.raw)*V, last)

    def test_pinball_and_coverage(self):
        totals = {}
        for r in rows("scores"):
            i, f = int(r["index0"]), r["forecast"]
            key = "history" if f == "HIST" else "boosted_market"
            j = ("0.05", "0.50", "0.95").index(r["level"])
            q = binary(self.raw["forecasts"][key][i][j])
            e = self.sample.observed["y"][i]-q
            self.assertEqual((F(r["quantile"]), r["security_id"]), (q, self.raw["ids"][i]))
            loss = (abs(e)+(2*F(r["level"])-1)*e)/2
            self.assertEqual(F(r["loss"]), loss)
            totals[i, f] = totals.get((i, f), F(0))+loss/3
        for r in rows("coverage"):
            i, f = int(r["index0"]), r["forecast"]
            self.assertEqual(F(r["loss"]), totals[i, f])
            y = self.sample.observed["y"][i]
            a, b, c = self.sample.nodes[f][i]
            self.assertEqual(int(r["median_sign"]), sign(y-b))
            self.assertEqual(r["position"] == "INSIDE", a <= y <= c)
            self.assertEqual(totals[i, "ML"]-totals[i, "HIST"], self.gaps["quantile", r["symbol"]])
        self.assertEqual(pinball(F(1), F(1), F(1, 20)), 0)
        self.assertTrue(all(coverage(x, (0, 1, 2)) == "INSIDE" for x in (0, 2)))

    def test_crps_direct(self):
        all_rows = {}
        for r in rows("crps"):
            m, f, method = r["model"], r["forecast"], r["method"]
            matrix = self.raw["H" if f == "HIST" else "B"][method]

            def project(t):
                return raw_projection(m, t, self.raw) if m else t[int(r["index0"])]

            xs = [project(tuple(map(binary, line))) for line in matrix]
            half = all_pairs(xs)
            self.assertEqual(F(r["half_pair"]), half)
            for case, col in (("y", "crps"), ("jan", "crps_jan"), ("p", "crps_p")):
                y = project(self.sample.observed[case])
                dist = sum(abs(x-y) for x in xs)/60
                self.assertEqual(F(r[col]), dist-half)
                if case == "y":
                    self.assertEqual((F(r["y"]), F(r["mean_abs"])), (y, dist))
                    self.assertEqual(int(r["below"]), sum(x < y for x in xs))
                    all_rows[method, f, m or r["symbol"]] = dist-half
        for method in METHODS:
            for symbol in self.sample.symbols:
                diff = all_rows[method, "ML", symbol]-all_rows[method, "HIST", symbol]
                self.assertEqual(diff, self.gaps["crps_"+method, symbol])
        for r in rows("portfolio"):
            gap = all_rows[r["method"], "ML", r["model"]]-all_rows[r["method"], "HIST", r["model"]]
            self.assertEqual(F(r["gap"]), gap)
            self.assertEqual(F(r["mean_abs_gap"])-F(r["half_pair_gap"]), gap)
            self.assertLess(gap, 0)

    def test_weights_and_positions(self):
        for m in BOOKS:
            pos = [r for r in rows("contributions") if r["model"] == m]
            self.assertEqual(sum(F(r["weight"]) for r in pos), 1)
            for r in pos:
                e = F(r["invested_micro"])
                self.assertEqual(e*F(r["y"])-int(r["fee_micro"]), F(r["result_micro"]))
                self.assertEqual(e*(F(r["y"])-F(r["jan"])), F(r["last_micro"]))
            for metric in METRICS:
                r = next(r for r in rows("weighted") if r["model"] == m and r["metric"] == metric)
                gap = F(r["gap"])
                self.assertEqual(gap, F(r["ml"])-F(r["hist"]))
                self.assertEqual(gap, sum(F(a[metric+"_contribution"]) for a in pos))
                self.assertEqual(gap, sum(F(a["weight"])*self.gaps[metric, a["symbol"]] for a in pos))
                self.assertEqual(gap, F(r["gap_jan"])+F(r["gap_last_change"]))
                if metric == "quantile":
                    self.assertEqual(gap, sum(F(z["gap"]) for z in rows("levels") if z["model"] == m)/3)
                else:
                    self.assertEqual(gap, F(r["mean_abs_gap"])-F(r["half_pair_gap"]))
                for a in pos:
                    self.assertEqual(F(a[metric+"_without"])*(1-F(a["weight"])),
                                     gap-F(a[metric+"_contribution"]))
                groups = [z for z in rows("groups") if z["model"] == m and z["metric"] == metric]
                self.assertEqual(gap, sum(F(g["contribution"]) for g in groups))
                self.assertEqual(sum(F(g["result_micro"]) for g in groups),
                                 V*raw_projection(m, self.sample.observed["y"], self.raw))

    def test_all_segments_by_dual_bound(self):
        for metric in METRICS:
            delta = {s: self.gaps[metric, s] for s in self.sample.symbols}
            for side, pick in (("lower", min), ("upper", max)):
                lines = [r for r in rows("bounds") if r["metric"] == metric and r["side"] == side]
                prior = None
                for k, r in zip(range(15, 0, -1), lines, strict=True):
                    a, b = F(r["cap_from"]), F(r["cap_to"])
                    self.assertEqual((a, b), (F(1, k+1), F(1, k)))
                    if prior is not None:
                        self.assertEqual(prior, F(r["gap_from"]))
                    prior = F(r["gap_to"])
                    for u in (a, (a+b)/2, b):
                        w = {s: u for s in r["at_cap"].split()}
                        w[r["residual"]] = 1-k*u
                        self.assertTrue(min(w.values()) >= 0 and max(w.values()) <= u and sum(w.values()) == 1)
                        value = F(r["slope"])*u+F(r["intercept"])
                        self.assertEqual(value, sum(delta[s]*x for s, x in w.items()))
                        # Двойственная оценка для любого допустимого вектора
                        z = delta[r["residual"]]
                        self.assertEqual(value, z+u*sum(pick(F(0), v-z) for v in delta.values()))
                        if u in (a, b):
                            self.assertEqual(value, F(r["gap_from" if u == a else "gap_to"]))

    def test_first_contacts(self):
        for r in rows("contacts"):
            metric = r["metric"]
            lines = [v for v in rows("bounds") if v["side"] == r["side"] and v["metric"] == metric]
            if r["side"] == "upper":
                self.assertTrue(all(min(F(v["gap_from"]), F(v["gap_to"])) > 0 for v in lines))
                self.assertEqual((r["status"], r["first"]), ("IMPOSSIBLE", ""))
                continue
            u = F(r["first"])
            self.assertEqual(F(r["last"]), u)
            w = [v for v in rows("witnesses") if v["metric"] == metric]
            self.assertEqual(sum(F(v["weight"]) for v in w), 1)
            self.assertEqual(max(F(v["weight"]) for v in w), u)
            self.assertEqual(sum(self.gaps[metric, v["symbol"]]*F(v["weight"]) for v in w), 0)
            for line in lines:
                for key in ("from", "to"):
                    self.assertEqual(sign(F(line["gap_"+key])), sign(u-F(line["cap_"+key])))
        self.assertEqual(zeros(pieces([F(0)]*4, "lower")), (F(1, 4), F(1)))
        self.assertEqual(zeros(pieces([F(-1), F(1)], "upper")), (F(1, 2), F(1, 2)))
        self.assertEqual(zeros(pieces([F(0), F(0), F(1)], "lower")), (F(1, 2), F(1)))

    def test_artifacts(self):
        info = json.loads((OUT/"result.json").read_text())
        self.assertEqual((info["transition"], info["label_identity"]), ("STOP", "UNKNOWN"))
        self.assertEqual(info["rows"], dict(scores=96, coverage=32, levels=12, crps=80, portfolio=8,
                         weighted=12, contributions=64, groups=36, ranking=48, bounds=90, contacts=6,
                         witnesses=48, actual_caps=12))
        for table, n in info["rows"].items():
            data = rows(table)
            self.assertEqual(len(data), n)
            self.assertTrue(all(r["scope"] == SCOPE for r in data))
        for name in ("positions", "limits"):
            ElementTree.parse(OUT/(name+".svg"))
        for line in (OUT/"sha256.txt").read_text().splitlines():
            digest, file = line.split()
            self.assertEqual(hashlib.sha256((OUT/file).read_bytes()).hexdigest(), digest)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        OUT = Path(sys.argv.pop(1))
    unittest.main(verbosity=2)
